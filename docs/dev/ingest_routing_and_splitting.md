# Automatic ingest: chemistry routing and acquisition splitting - design

- **Status:** building
- **As of:** 2026-11-03
- **Tracked in:** [Automatic ingest: routing and splitting](https://linear.app/ultra-trace/project/automatic-ingest-routing-and-splitting-68acd9575fa9) (Linear) and GitHub #2098
- **Supersedes:** `ionization_method_config.md` (retired 2026-10-22; its target model is in phase 8 of section 10)
- **What:** Automatic ingest: binding a file's chemistry by evidence and splitting it into streams, segments and windows.

Status: **phases 0 and 1 shipped; phase 2 shipped up to its backfill
re-run and per-site switch; the composite cut - several m/z ranges of one
chemistry stitched into one spectrum - is built through its readers: the
streams are detected and stitched in the peak store, the spectrum, the peak
listing, the item TIC and the exports read the stitch, each segment is
calibrated and fitted an instrument function of its own, and the files
acquired before the switch were re-processed on the two sites that acquire
composites, and it is on by default from 1.14.0 (decision 19); what phases
3 and 4 still owe is step 9's overlap-drift warning
and layout override, the per-stream stale rebuild (step 6) and MS2 routes
taking the stream; phase 8, the profiles, is filed as milestone 9 of the
Linear project, and of its target model the `Instrument` row and the
versioned ionization setup are built (MAS-300, 2026-10-27), and so are the
seeded profiles' calibrant and diagnostic collections (MAS-312), the rest
unbuilt (MAS-313, MAS-337, MAS-344);
detection is built as an audit: it reads each file's chemistry off its
reagent ions and binds nothing, and its first production read fails
the rung's gate at one site** (2026-11-03). Written for issue #2098 ("Split files into
samples by scan attributes"), which carries the checklist of pull
requests. Decisions 1 to 5, 7, 9, 11 to 16, 18 and 19 in section 12 are
settled; 6, 8 and 10 are open; 17 was decided on 2026-10-10 (a layout
override is built when a layout needs one). MAS-249's, made for MAS-208,
revises decision 14.

## Picking this up

The feature: when a file arrives, Mascope works out on its own

- **which chemistry applies**, per part of the file, from what the file
  carries - its acquisition method and scan parameters - without a filename
  token or any configuration by the person who uploaded it;
- **how to split it by experiment**: each experiment the acquisition method
  defines becomes a part of its own, whatever sets it apart - MS order,
  polarity, scan range, scan mode, microscans or anything else;
- optionally, **how to split it by time or by a signal trace**.

The unit a person sees is the **chemistry profile**: a shipped, system-owned
description of one chemistry that carries everything the pipeline needs -
the adduct panel, the reagent-ion library that anchors the m/z calibration
and diagnoses the spectrum, and the evidence that recognises it. A regular
user picks a profile once, when a file first arrives from an unseen method,
and never edits one. Ionization modes with filename tokens, hand-typed
mechanisms and hand-built calibrant collections remain, as the advanced path
for exotic chemistries and calibration standards. Section 5.1 says how far
the profile has been built.

Beside the profiles Mascope ships **standard acquisition methods**: a method
file per chemistry and instrument type for the operator to load, and a
catalogue entry naming the profile it runs. A site on a shipped method gets
its chemistry on its first file with no click at all; a site on its own
method gets it after one (5.3). The standard methods are also where files
with several scan ranges of one chemistry come from, and stitching those
ranges into one spectrum per polarity - the composite cut - is the first
cut of the stream work (4.5), the thing being built (decided 2026-10-05
as a split, turned into a stitch on 2026-10-06 on a site's measurement).

The design in one paragraph. A physical acquisition (`sample_file`) is
partitioned into **streams**: the scans of one experiment of its method -
one scan event - within one chemistry epoch. Each stream gets its own peak
rows, time axis, instrument function, m/z calibration and chemistry
**binding**. Where a method measures one chemistry as several m/z ranges,
those streams are the **segments** of a **composite**: one spectrum per
polarity, each m/z taken from the segment that owns it, and one item, as a
file gets today (4.5). A stream is cut into
**windows** by a per-instrument, versioned **recipe**. Every (stream, window)
**part** becomes one sample item.

Chemistry is bound by a ladder of evidence, strongest rung first (section
5.2):

0. a declaration;
1. an explicit choice;
2. a method binding a person has confirmed;
3. the filename token, matched within the instrument's own modes;
4. a method binding learned from the files before it;
5. detection from the reagent ions.

The token is the advanced path's override: it outranks what the system has
learned and yields to what a person has confirmed. (Rung 4 once held an
instrument default, since dropped - section 5.2 says why.)

Anything unresolved is parked as "needs a chemistry", visibly, instead of
failing silently. Detection reads every bound or parked file's chemistry
off its reagent ions and stores the call beside the rung that bound it, as
an audit; it binds nothing until it is measured on production, and then
suggests a chemistry for the parked file (5.4, decision 3).

Read sections 1 and 2 for the problem and the evidence, 3 for the model, 4.5
for the composite cut, 5.1 for the profile, 5.3 for the catalogue, and 10
for the plan and how it lands. Section 9.1 carries
the three rules that keep already-processed files as they are. Every pull
request for this work updates the table below and ticks its item on #2098.

| Phase | Content | State |
|---|---|---|
| 0 | Stop losing information: method identity, stream census, token-rule and notification fixes | shipped |
| 1 | Per-file processing state, persistent notifications, "needs a chemistry" | shipped (#2164, #2166-#2169) |
| 2 | Method bindings: routing without tokens | learned in shadow on every server (#2193, #2196, #2206, #2226), measured (5.7), item provenance (#2254), the row-following learner (#2255), the rung (#2264) and the disagreement report (#2267) shipped; the backfill re-run and the per-site switch remain, section 10 lists them |
| 8 | Chemistry profiles as the unit: complete the seeded profiles, ship the standard methods and their catalogue, list the profiles, a profile-first surface, batches named after the profile | open; follows the stream first cut, or runs beside it when there are hands for both (decided 2026-10-05). The seeded profiles carry their calibrant and diagnostic collections (MAS-312) |
| 3 | The part contract: stream and window honoured by every consumer | **in progress**: the composite cut, for files whose method measures more than one thing in a polarity (4.5), leads the work after phase 2 (decided 2026-10-05; a stitch, not a split, since 2026-10-06). The census keys streams on the method's experiments (#2273), the reader selects one stream's scans (#2278), and peak detection and the peak store follow a stream behind `composite_scan_streams` (#2279), and the store is stitched - the map, the per-peak mask, the overlap readings and the stitched sum signal (#2297); the stream table is in the schema with its composite column (#2282) and written for every file, each polarity's item pointing at its composite or its one stream (#2283), and the readers of the peak list take the composite's rows, each averaged over its own stream's scans (#2307); a re-processing detects a file's peaks again under the setting as it is then, so files converted before it was switched can be stitched (#2328); the item TIC and the per-scan export read the scans the store holds, an item made by hand reads the row the pipeline's item reads, and a spectrum that meets a stale store asks for its rebuild (#2329); the spectrum and the peak listing name each segment, and the sample's views draw the scan ranges apart (#2330); each segment is calibrated by a factor of its own, fitted on the calibrants it holds or taken from a neighbour (#2332), and the calibration dialog and the sample's badge say which (#2333); a stitched file's processing detail says what its ranges read where they overlap and which have no fit of their own (#2334); each segment is fitted an instrument function of its own, which its peaks are read under and the detail states (4.3); **phase 8 run** on the two sites that acquire composites (2026-10-15 and 16): one site's 7,312 pooled files from before its switch re-processed and stitched in ten hours, 2.5 s a file inside batches of 25 paced against the live ingest, leaving 45 files parked without a chemistry and one single-stream file; the other site's 889 files, stitched on arrival under 1.11.0, re-processed in 81 minutes at 3.0 s a file for their calibration per range; the ingest, the pipeline and error tracking undisturbed throughout - the operator's steps are in [maintaining.md](../maintaining.md#the-composite-cut) |
| 4 | Per-stream state: calibration and instrument function per segment, MS2 | open; its per-segment calibration is built with the composite cut (#2332) and shown with it (#2333), and so is its instrument function per segment; follows 3 on the same track; no rebuild script (4.5, 9.1) |
| 5 | Chemistry detection: audit first, then provisional binding | **audit built** (MAS-92, #2649): the detector reads each bound or parked file's MS1 polarities off the reagent libraries and stores its call beside the rung that bound them (`sample_file.binding_evidence`); on the labelled corpus 92 calls, none wrong, 53% no call, in-sample (5.4). **Production read** (MAS-501, 2026-11-03): 3 wrong of 12,880 calls, but 2.0% at one TOF site, nitrate called on ambient-ion spectra, so the rung waits for a rules version that holds them off (#2846). Rules version 2 (MAS-640) widens the TOF anchor window to 300 ppm, for a TOF whose axis sat past 200 ppm; version 3 (MAS-639) holds a TOF's nitrate call to a signal floor, which keeps the air's nitrate off; version 4 (MAS-1244) caps the anchors' spread at the claim window; version 5 (MAS-1607) reads a TOF's positive spectrum for a PTR's hydronium |
| 6 | Recipes: time and trace windows, preview and apply | open |
| 7 | Declarations from the instrument side, MS2-only parts, manual acquisitions | open; its first declaration channel is built: a record of the whole file that the control program writes and the File Agent sends, which binds the file at rung 0 ([acquisition_sidecar.md](acquisition_sidecar.md)); MS2 parts: first cut built (4.2) - a file with no MS1 scans is stored and, where nothing binds it, filed as an MS2 part; centroid-only scans built (#1241): scans that stored their centroids alone are summed as their centroids, and their peaks are the instrument's |

Related designs, and how this one relates to them (section 13):

- `ionization_method_config.md` (retired 2026-10-22; its target model is carried into
  phase 8 below): method identity and routing order.
- `chemistry_profiles.md`: the profiles themselves, and the versioned row a
  seeded profile migrates into (5.1).
- `multi_sample_items_per_file.md`: on
  `claude/multi-sample-file-generation-31b141`; windows.
- The setup-simplification proposal of 2026-09-03: a private design page.
  Its agent and upload steps shipped as #2044, #2046 and #2070.

---

## 1. The problem

### 1.1 What happens to a file today

1. The upload lands in `filestreams`. The converter reads the file's
   properties (`SampleFileProps`), fits one instrument function on the whole
   summed signal, and detects peaks once per polarity. Detection pools every
   MS1 scan of that polarity into one peak store, on one time axis made of
   the MS1 scans of both polarities. The converter then posts the
   `sample_file` row (`BaseFileProcessor._process_file`).
2. `_auto_process_sample_file` gets or creates the instrument's acquisition
   workspace and year dataset. It then calls `create_acquisition_batches_and_items`.
3. Routing is `resolve_ionization_modes_by_tokens`: a mode applies when its
   token is a substring of the stored file name and its polarity occurs in
   the file. There must be exactly as many matches as the file has
   polarities.
4. Each matched mode yields one whole-file ACQUISITION sample item, filed in
   the daily batch `"<date> <mode name> acquisition"`. Each item is then
   calibrated (if the mode names a calibrant collection), matched and,
   when enabled, assigned. A blank file skips all three (#2170), and a TOF
   file with no fit is refused at matching (section 1.2).

### 1.2 What is wrong with that

| Problem | Where | Effect |
|---|---|---|
| Routing is a substring of the file name | `resolve_ionization_modes_by_tokens` | Configuration has to be written into file names. Tokens from different sites cannot be merged. A `+-` file that matched two `+` tokens was accepted until #2158. `resolve_ionization_modes_by_peaks` is a `NotImplementedError` stub. |
| An unrouted file is a row with no samples | `_auto_process_sample_file` | The failure notification went only to the uploading account's room. For agent uploads that is the machine account, so nobody saw it (#1910). Since #2159 it also reaches the instrument room, and a paired agent's errors go to the device sponsor. Since #2166 it is also kept until read for the sponsor or uploader and the instrument workspace's owners. |
| Scans are selected by polarity, MS order and time only | `OpenTFRawBackend._selected`, `ScanSelector` | Two same-polarity streams with different scan ranges or scan modes are pooled into one averaged spectrum, one peak list, one time axis and one instrument fit. Averages divide by every selected scan, so an ion seen by only one range is diluted. |
| An item's window is stored and then ignored | `compute_match_isotopes`, `extract_peaks`, peak-assignment peak loading, calibration, `create_sample_items` TIC | A windowed item is matched and assigned as if it were the whole polarity. |
| Calibration and the instrument function are per file | `calibration_mz_fit` `_apply_sync`, `calibration_mz_apply` | Two items of one file share one m/z factor. Applying a new fit rescales every peak row in the file and removes the matches of every item in the file. #2153 contains the damage: every sample of a file is calibrated before any is matched, and a file with two calibrating modes is not calibrated at all. |
| A TOF file with no fit is never matched | `create_sample_file`, the verified gate in `match_compute_sample` | Registration stores a TOF file's converter coefficients as a record marked `unfitted` and not verified, and the gate refuses it. A TOF file whose mode names no calibrant collection is therefore never matched. Every run used to end on the gate's warning to calibrate the file, though the pipeline has no calibrants to calibrate it against; since phase 0 item 8 the pipeline holds the file back and records why. |
| MS2-only acquisitions are refused; MS2 is reachable only through an item's polarity and window | `RawProcessor._get_sample_file_props`, `api/new/ms2` | #2068. A file nothing binds has no item, so its MS2 data cannot be read until it has a chemistry - which a file with no MS1 scans would never need. 4.2 says how each is handled. |
| The method identity was lost | `RawProcessor.method_file` returned `""` | Orbitrap files ingested from July 2026 carry no method name, and it is the routing key section 2.4 argues for. #2155 reads it again, and its `populate_orbitrap_method_file` script restores it on the files already ingested. |
| Nothing recorded how far a file got | `sample_file` | The File Agent only learns that its bytes arrived. Phase 1 records a processing status on each file. |

---

## 2. What the data says

All numbers are aggregates, measured 2026-09-17. Nothing in this section
names a site.

### 2.1 Fleet shape

Read-only counts over every production server:

| | |
|---|---|
| Sample files | 698,512. Orbitrap 691,159 (98.9%), TOF 7,353 |
| Orbitrap length | up to 2 min: 94.2%; 2-10 min: 3.4%; 10-60 min: 2.3%; 1-6 h: 574 files; over 6 h: 19 |
| TOF length | 20-minute files at one site; 1-2 h at another; minutes elsewhere |
| Dual-polarity files | 2,235 (0.32%). All but 10 are on one server |
| Files with no acquisition sample | 1,429 of all files (0.20%), but 196 of the dual-polarity files (8.8%). All 10 dual-polarity files at the second site have none |
| Ionization modes configured | 212 across all servers |
| Orbitrap `method_file` populated | On the two servers checked: 98% and 100% of files in the first half of 2026, and **none since July 2026** (0 of 72,715 and 0 of 18,745) |

Most sites already split in time at the instrument: one file per sample, tens
of seconds long. Long files come from a minority of sites and from
experiments. The internal server holds MS2 acquisitions; the fleet-wide
counts above do not separate them.

A defect surfaced here. On the internal server, 10 dual-polarity files have a
calibrant collection on both modes. In 4 of them, the first-processed sample
has no matches; in none of them is the second sample missing its matches. That
is what section 1.2's per-file calibration predicts: the second item's
calibration removes the first item's matches. The other 2,025 dual-polarity
files on that server have no calibrating mode at all, and none has exactly
one. #2153 fixed the ordering: its tests fail on the code before it.

### 2.2 Scan streams in the regression corpus

The internal fleet regression corpus is 201 de-identified files from every
production site, internal only. It holds 185 Orbitrap files, of which OpenTFRaw
reads all 185 at the pinned version. Three of them, each a single scan, failed
in OpenTFRaw's search for the trailer's layout when the census was taken
([Sigilweaver/OpenTFRaw#54](https://github.com/Sigilweaver/OpenTFRaw/pull/54),
fixed upstream in 1.5.0 and carried by the pin since); the numbers below still
describe the 182 the census covered. A read-only census
grouped every file's scans by Thermo filter string:

- **180 files hold a single scan stream.**
- **2 files hold several**, and both switch polarity.
  - One alternates two streams, one scan range per polarity, in 4 blocks.
  - The other has **four** streams, two scan ranges per polarity, in 8
    blocks of 13-41 scans. Today each polarity's two ranges are pooled into
    one spectrum. Read by scan event (4.1), the eight blocks are eight
    experiments, and become one item each.
- No file in this corpus has MS2 scans; the corpus was picked for small
  specimens. 6 streams are SIM.
- Trailer values that vary *within* a stream: maximum injection time (15
  streams), lock-mass-found count (10), scan event number (4), microscan
  count (1). The FT resolution never varied within a filter.
- The analog inputs A and B are recorded and constant at 0 V in 166 files,
  and absent in 16. The reader returned no status log for the first, middle
  or last scan of any file.
- An MS1 stream has a median of 8 scans (p10 3, p90 43, max 1,486), with a
  median spacing of 3.9 s.

Multi-stream files are rare. When they occur, today's pooling is wrong
rather than merely coarse.

**What a site that wants multi-range files runs today** (one production
Orbitrap, read on 2026-10-05, read-only). Four methods of twenty seconds
each - two scan ranges in each polarity, one that includes the reagent ion
and one that starts above it - cycled as separate files around the clock:
about 2,500 files a day, each a single stream. A cycle takes about 134 s
and records 80 s of it. The rest, two fifths of the cycle, is the gap
between one file and the next, and whatever happened in the sample during
it is context the neighbouring range never sees. Acquiring the ranges in
one file is meant to remove both, and it is the case the first stream cut
is built for (4.5). One of the four methods also turned out to hold two
scan events under one filter, which the census cannot tell apart (4.1).

### 2.3 Can a spectrum name its own chemistry?

The probe:

- **Labels.** Each corpus file routed by its token has a known chemistry:
  the mechanisms of the mode it resolves to.
- **Scoring.** A deliberately naive detector took each MS1 stream's top 30
  summed centroids and matched them, within 10 ppm on the uncalibrated axis,
  against reagent libraries for bromide, nitrate, 15N-nitrate, iodide,
  uronium, charge transfer, hydronium and an amine reagent. A profile was
  called when:
  - a primary reagent ion ranked in the top five;
  - the library explained at least 20% of the top-30 intensity;
  - the call won by a factor of two over the runner-up.

| Outcome over 155 labelled MS1 streams | Streams |
|---|---|
| Correct | 64 (41%) |
| No call | 84 (54%). In 34 of them, no anchor ion of the true chemistry is inside the scan range |
| Wrong | 3. A 15N-nitrate stream called nitrate; an ambient negative-ion stream called nitrate; one labelling artefact of the probe |
| Ambient-ion streams called nitrate | 3. Natural NO3- dominates negative ambient spectra |
| Ambiguous | 1 |

Many methods deliberately start the scan range above the reagent ions
(`mz122-600` under uronium, `mz128-600` under 15N-nitrate, `mz82-750` under
bromide), so a reagent fingerprint cannot see what the instrument never
recorded. **Detection can suggest and audit. It cannot be the primary router,
and it must abstain rather than guess.**

The detector did call 17 of the 31 streams whose files matched no token.
These are files routing drops today, but the calls are unlabelled, so their
accuracy is unknown.

### 2.4 Is the acquisition method a routing key?

| Key | Keys | Keys carrying more than one chemistry |
|---|---|---|
| (instrument, method file name) | 119 | **0** |
| method file name, fleet-wide | 109 | 0 |
| (instrument, polarity, scan range) | 71 | 9 (47 files) |
| (instrument, polarity) | 33 | **13** (120 of 152 files) |

145 of the 152 labelled files carry a method file name.

Most methods have a single file in the corpus (19 keys have more than one),
so this is "no counterexample found", not a proof. A reagent bottle changed
under an unchanged method would break it, and that case is exactly what the
detection audit exists for.

**The counterexample, measured on the fleet.** The same key over 609,383
production files with a method name, chemistry read from the mode's
mechanisms rather than its name, splits by instrument class:

| | Orbitrap | TOF |
|---|---|---|
| Keys | 408 | 295 |
| Keys carrying more than one chemistry | 18 (4%) | 3 (1%) |
| **Files** under such a key | **17,195 (3.0%)** | **34,335 (82.2%)** |

Count keys and TOF looks the safer of the two; count files and it is the
unusable one. One key covers nearly every TOF file: `currentacquisition.ini`
is the Tofwerk default, a constant, and three instruments on two servers all
report it with two to four chemistries under it. A fourth reports it with one
chemistry so far, which is worse than it looks - it would learn a binding and
override a correct token the day the reagent changes. A fifth names its
configuration per acquisition, 285 keys over 5,784 files, so nothing repeats
often enough to learn from.

The Orbitrap conflicts are what the corpus predicted: one method run with
different reagents (bromide against nitrate, ~10,500 files) and labelled
against unlabelled nitrate (~5,100).

Read at the level of mode *records* rather than chemistries, 36% of Orbitrap
files look ambiguous. Almost all of that is several mode rows for one
chemistry - `AutoGenerated1-` beside `Bromide No RI`, `X` beside `X Zero` -
and on two servers the record-level ambiguity runs to five figures while the
chemistry-level ambiguity is zero. Seeded system-owned modes (section 12,
decision 1) are therefore not housekeeping: they are what makes the method
key usable at all.

Two rules follow, and section 5.3 carries them:

- a key routes only once its history agrees on one chemistry;
- a method name that is a constant is treated as no method name.

It still settles two questions:

- The implicit "one mode per instrument and polarity" rule, proposed as a
  default in the setup-simplification proposal, would misroute most files on
  multi-source instruments.
- Of the keys a server could learn, the method name is consistent where the
  scan range is not.

### 2.5 A trace example

A 4.6 h negative-mode nitrate acquisition in the corpus (1,486 scans, one
stream) contains two SO2 exposure periods.

- NO3- stays at 1.2-1.5 million counts throughout.
- SO2- and SO4- step by two to three orders of magnitude.
- Classifying each scan by the larger of NO3- and SO2- yields five clean
  blocks: 73, 681, 197, 486 and 49 scans.

Nothing about the chemistry changes. The sample condition does, and a
threshold on one ion's trace finds it.

### 2.6 What this means for the design

- **Scan-type splitting is a correctness guard for a small population plus
  the way into MS2.** It must be invisible for the 99% of single-stream
  files: identical stores, identical items.
- **Routing should be learned on the acquisition method.** Detection audits
  every binding and suggests one on first contact; it never binds silently.
- **Instrument plus polarity is not a safe implicit key**, and an instrument
  has no default chemistry to fall back on either (5.2).
- **Time and trace splitting serve two different needs:**
  - chemistry epochs, where a control program switches reagents inside one
    file;
  - condition windows, where the reagent is steady and an analyte or valve
    trace changes, as in 2.5.

---

## 3. The model

### 3.1 Terms

- **Acquisition.** The physical file: one `sample_file` row, one filestore
  directory, one upload. Unchanged.
- **Scan signature.** What the instrument was told to measure in a scan:
  analyzer, polarity, ionization source, scan mode, MS order, scan ranges,
  source fragmentation, FAIMS CV and resolution setting, with the precursor
  and activation for MSn (section 4.1). It describes a stream and decides
  which batch its item joins; what a stream *is* comes from the experiment.
- **Chemistry epoch.** An interval with one chemistry. A stream has exactly
  one epoch unless a recipe cuts epochs (section 6.5).
- **Experiment.** One scan definition of the acquisition method, under the
  name the method editor gives it. Every scan records the experiment that
  produced it, as its scan event (section 4.1).
- **Stream.** The scans of one experiment of one acquisition, within one
  epoch. Where a file records no experiment - a manual acquisition - it is
  the scans that share a signature. A stream owns:
  - its peak rows and time axis;
  - its instrument function and m/z calibration;
  - its chemistry binding.
- **Segment.** A stream that is one of several m/z ranges a method measures
  of one chemistry, with its own range, microscans, AGC target and fill
  (4.5).
- **Composite.** One polarity's segments stitched into one spectrum: each
  m/z is taken from the one segment that owns it under a stitch map (4.5).
  A composite is a stream of streams - it has a row, its peak rows and sum
  signal are its segments' within the m/z each owns, and its calibration
  is theirs - and it is what a composite file's item points at.
- **Stitch map.** Which segment owns each m/z interval of a composite:
  computed from the segments' ranges and microscans by default, fixed by
  an acquisition layout where one is known.
- **Window.** An interval [t0, t1] inside a stream.
- **Part.** A (stream, window) pair, the stream a composite where the file
  holds one. **One part is one sample item.**
- **Binding.** The link from a stream to the ionization mode that interprets
  it, with its source, state and evidence (section 5).
- **Recipe.** Versioned, per-instrument rules that decide:
  - how epochs and windows are cut;
  - the chemistry ladder;
  - how parts are batched (section 7).

### 3.2 The part contract

> A sample item's signal is the aggregate of the scans of its stream that
> fall inside [t0, t1]; for a composite, of each segment's scans, within
> the m/z that segment owns.

Every consumer honours this: peak listing, spectrum, matching, assignment,
calibration candidates, TIC, exports and MS2.

Today the contract is "the scans of the item's polarity", with the window
ignored by most consumers. That is the degenerate case where the stream is
the polarity and the window is the whole file. That case must keep producing
byte-identical results.

### 3.3 Pipeline

```mermaid
graph LR
    U[Upload] --> C["Convert:<br/>props + stream census"]
    C --> D["Detect peaks per stream,<br/>stitch the composites"]
    D --> B["Bind chemistry per stream<br/>(ladder + audit)"]
    B -->|bound| W[Cut windows<br/>by recipe]
    B -->|unresolved| P[Park:<br/>needs a chemistry]
    P -->|resolved by a person| W
    W --> I[Create items<br/>and batches]
    I --> K[Calibrate<br/>per stream]
    K --> M[Match and assign<br/>per item]
    M --> S[Status + notifications]
```

Each stage writes the file's processing state (section 5.6). A stream that
cannot be bound stops at "park". The rest of the file continues.

### 3.4 Why parts are not sample files

The 2025 brainstorm in #749 proposed chunking acquisitions into several
`sample_file` rows. This design keeps one row per physical file:

- `sample_file.filename` is unique.
- The instrument and date are read off that name in more than forty places,
  including the filestore layout.
- The physical file is the unit of upload, deduplication, conversion and
  deletion.

Parts are logical. Streams get their own table (section 4.4) and items point
at them.

---

## 4. Streams: splitting by scan type

### 4.1 The scan signature

| Field | Source | In the default key | Note |
|---|---|---|---|
| Analyzer | filter (`FTMS`, `ITMS`, `ASTMS`) | yes | |
| Polarity | filter | yes | today's only split |
| Scan data type | filter (`p` / `c`) | yes | centroid-only scans cannot join a profile average |
| Ionization source | filter (`NSI`, `ESI`, `APCI`, ...) | yes | a different source is a different chemistry |
| Source fragmentation | filter (`sid=`) | yes | |
| FAIMS CV | filter (`cv=`) | yes | |
| Scan mode | filter (`Full`, `SIM`, `SRM`, ...) | yes | |
| MS order | filter (`ms`, `ms2`, ...) | yes | |
| Scan ranges | filter (`[lo-hi]`, several for multiplexed SIM) | yes | |
| Precursor and activation | filter (`123.4567@hcd30.00`) | for targeted MSn only | data-dependent scans fold into one family per parent; this matches today's MS2 grouping key |
| FT resolution | trailer (`FT Resolution:`) | yes | not in the filter; constant within a filter across the corpus |
| Scan segment and scan event | scan index; the trailer's `Scan Segment:` and `Scan Event:` agree with it | as identity | the experiment of the method: its scan event, numbered within its segment. The pair decides what a stream is, and joins the key text only where one filter carries more than one (below) |
| Microscans, AGC target, injection time, lock-mass state | trailer | no | recorded on the stream as attributes, with their variation. A method that changes one defines another experiment, which is its own stream with its own fit (4.3); the microscan count says which segment owns an m/z two segments of a composite claim (4.5) |

The signature needs **one** filter-string parser, written and tested in
`mascope_thermo`. It serves both backends:

- OpenTFRaw exposes only the string (`scan_filter`, and `filter_string` on
  every scan dict).
- The DLL backend could use `IScanFilter`, but parsing the same canonical
  string on both keeps them in parity.

A Tofwerk file is one stream: a single `IonMode` and one mass axis, because
the reader exposes no per-scan setting to split on. TOF parts come only from
epochs and windows until it does; a TOF instrument function is therefore a
per-file fit until then, and follows the signature once a setting enters it
(4.3).

The stream key is a stable, normalised rendering of the key fields. For a
single-polarity file whose scans all share one signature, the key reduces to
the polarity, so stores written today read as streams without a rebuild
(section 9).

**Two experiments can share one filter, and the filter cannot tell them
apart.** A production nitrate method, read scan by scan on 2026-10-05,
defines two scan events with the same analyzer, range and resolution: seven
scans of one microscan at an AGC target of 3e5 in the file's first two
seconds, then seven scans of ten microscans at 1e6 over the eighteen that
remain. Their filter strings are identical. So the phase 0 census reports one
stream in one block - with the microscan count, the AGC target, the maximum
injection time and the scan event among the trailer values that vary - and
the pipeline averages all fourteen scans as equals. The first event is
intended, and it is not the measurement the second one is: a tenth of the
transients per scan at a third of the ion population, taken while the source
is still settling (the injection time of its first scans can sit at a fifth
of the rest). In a per-scan average those two seconds weigh as much as the
eighteen that follow.

The corpus does not hold this shape. A census of scan events over its 182
readable Orbitrap files (2026-10-05) found:

- **180 files with one event and one filter.**
- **No event that spans two filters**, in any file. Splitting by event can
  only refine today's key, never merge across it.
- **Two files where one filter carries several events**, both
  polarity-switching methods of one site. In both the events are *repeats*:
  the same range, microscans and AGC target defined again later in the
  method, each one a contiguous block. These are the four streams of 2.2
  whose event number varies. One file alternates two definitions twice; the
  other runs eight experiments in an hour, three of them the same positive
  scan and three the same negative one.
- **14 files that record no event at all** (event and segment 0), from
  eleven instruments. Five of those instruments record an event in their
  other corpus files, so it follows from how an acquisition was started
  rather than from the instrument. One of the fourteen changes its
  microscan count part way through - the one stream of 2.2 whose microscans
  vary - and nothing in the file marks where.
- **Within one recorded event the AGC target and the microscan count never
  vary.** The maximum injection time does, in 15 of 192 groups.

So the production method above is the first seen whose events differ in
their settings under one filter.

**One experiment, one stream** (decided 2026-10-05, decision 14). An
acquisition method is built of experiments, each defining its scan
parameters, and every scan records the one that produced it as its scan
event. A stream is the scans of one event. Which parameters set two
experiments apart is never asked: the operator defined two, so Mascope
shows two. Nothing is configured, at a site or in a recipe.

The event number joins the key text only where one filter carries more than
one event. A file with one event per filter - 180 of the 182 above - keeps
the key it has, so no store goes stale. No method binding re-keys either,
for any file: a binding's signature class is built from what each stream
measured, not from what it is called (5.3).

**A key names a stream in its file; its identity names it anywhere.** The
rule above makes a key depend on the rest of its file. A method that runs
negative, positive, negative, positive names its second experiment
`... event=2` in a complete run and by the bare signature in a run stopped
before the fourth, where nothing shares its signature. So a stream carries
both: `key`, unique within its file and used only there - the reader's
selection, the store's labels, the stream row - and its identity, the
signature key with the segment and the scan event, which reads the same in
every file of one method. Nothing that compares streams across files may use
the key, and not every such comparison wants the whole identity:

- **the signature class** compares `signature_key` alone, which is what
  keeps a class from moving with a method's layout;
- **the batch a stream's item joins** (4.5) compares what the experiment
  measured - its signature with the microscan count and the AGC target -
  and not where it sits in the method;
- **per-stream bindings** are open, and the triple is not their default.
  Keyed on it, a method edited to insert an experiment would shift every
  later event number and orphan each of its bindings, and one chemistry run
  at events 1 and 3 would be learned twice: the sensitivity the class was
  just moved away from. The step that builds them decides.

**An experiment is a scan event within a segment.** A method numbers its
scan events within each of its segments, so a settle-then-measure method
written as two segments has an event 1 in each, under one filter, and the
event alone would pool them. The identity is therefore the pair, and the key
names the segment only outside the method's first
(`... segment=2 event=1`). The pair is how the vendor library addresses a
method's events: `IScanEvents`, the type of an open file's `ScanEvents`,
gives a count of `Segments`, `GetEventCount(segment)` for each, and
`GetEvent(segment, eventNumber)`. On the 171 corpus files that record
events, every scan's pair is one of the pairs its method's own table holds.
Every one of those files is in one segment, though: that a second segment
starts again at event 1 is read off that interface, not off a file.

Picking grouping parameters instead - the range, the microscan count and so
on - was the alternative, and was turned down. Each parameter would need a
rule for what counts as a difference, and the census shows that is not
idle: the maximum injection time varies within one event in 15 of 192
groups without meaning anything. The event is the method's own statement of
where one measurement ends and the next begins, and an event boundary is
always a block the method set, never something that flickers within a
filter.

**A repeated experiment is one stream per repeat in the census** (decided
with it), and the census is where that ends. A method that defines the
same scan again later, as both corpus files do, lists a stream for each:
eight from the hour-long file, where the filter alone gives four, each one
contiguous block. The items no longer follow the census one to one
(revised 2026-10-06, decision 14): streams of one signature and the same
settings are one segment of their polarity's composite (4.5), so that file
gets one item per polarity, as it does today, and its repeats are averaged
together, gap and all, as the pipeline averages them now. Cutting them
apart by time is a window's job (section 6). One item per repeat, and
batches gathered by what was measured, are withdrawn with the split they
served. Built so far (#2297): a polarity that holds nothing but the runs of
one experiment is detected whole, which averages them as the pipeline does
now. A run that repeats beside another experiment is still a stream of its
own (4.5).

**Streams on one range at one microscan count are one thing measured**
(decided 2026-10-22, MAS-249; built in MAS-208). A method can also run one
range twice under two filters: a targeted MS2 file of the corpus (#2422)
runs its survey scan at one resolution and then at another, the same range,
microscans and AGC target, and records no event. The census lists two
streams, one per signature, as it should. But the stitch can rank two
streams only by their ranges and microscans, so such streams are counted as
repeats are: a polarity of nothing but them is detected whole, whatever
sets them apart otherwise - the resolution, the scan mode, the AGC target,
the event - and whether they follow each other or interleave. Time order
is no signal: every composite in reach runs each window as one contiguous
block too. The settle-then-measure method stays two things measured, by its
microscans. Splitting such a polarity in time is a window's job (section 6),
listed among phase 6's gates. The stitch's side of it is in 4.5.

**A file that records no event keeps the filter as its key.** Those are
manual acquisitions, started with no method file loaded, and a setting
changed by hand part way through leaves no mark in them. Splitting them
where a declared setting changes is recorded under phase 7 and is not a
priority: methods first.

**As built** (#2273), for the census; nothing is processed differently by
it. Four things the build settled:

- **"Records no event" is read off the file, not inferred.** The scan index
  holds an unset marker for the event on every scan of the fourteen files
  above, where a file with a method counts its events from 0. Both reader
  backends report it alike, and report the same event for every scan of the
  corpus's 185 files (5,476 scans, with the reader as pinned).
- **The segment and the event are counted from 1**, as the method and the
  trailer's `Scan Segment:` and `Scan Event:` count them, and the event
  closes the key as `... R=120000 event=2`. An MS1 stream carries both as
  `scan_segment` and `scan_event`, whether or not its key shows them, and
  its bare signature as `signature_key`.
- **The corpus under the new key:** 183 of 185 files keep every key. The two
  polarity-switching files go from four streams to eight and from two to
  four, each new stream one contiguous block. No signature class moves, for
  those two or any other, because the class reads the signature keys.
- **MSn scans stay keyed by signature for now, and say nothing of their
  experiment.** The corpus holds no MSn scan, so what a dependent scan's
  event counts - its experiment, or its place in the cycle - is unmeasured,
  and the one family per parent of 4.2 must not become one stream per slot.
  An MSn stream carries neither `scan_segment` nor `scan_event`: a missing
  key says "not grouped by it", where `None` on an MS1 stream says "the file
  records none". Phase 4 measures it on the internal MS2 acquisitions before
  it attaches them.

### 4.2 MS2 and above

- **Data-dependent MS2.** One family stream per parent. The parent is the MS1
  stream with the same polarity, source and CV that brackets the MS2 scans in
  time.
- **Targeted or manual MS2.** One stream per (precursor, activation), as
  today's grouping already does. The parent is the MS1 stream of the same
  polarity that precedes the block. Manual acquisitions record MS1 first and
  MS2 after, so the brackets rule would find nothing.
- **Default.** MS2 streams create no sample items. They are reached from
  their parent's item, and the MS2 routes gain a stream parameter next to
  `t0`/`t1`/`polarity`.
- **MS2 parts.** An MS2 stream with no parent item to be reached through
  becomes a part of its own. The first cut is built (below).
- **The scan event.** MSn streams are keyed by signature alone, not by the
  experiment that produced them, until what their event counts has been
  measured (4.1).

**What links a fragment scan to its precursor.** A method records each
dependent scan's master scan and every scan's event. A manual acquisition
records neither: on the stepped-energy files measured for this (2026-10-05)
the master scan number and the scan event are 0 on every scan. So nothing
here may lean on either:

- The **precursor and the activation** are read from the fragment scan's own
  filter (`445.1200@hcd30.00`), by one parser both reader backends share
  (`backend._parse_ms2_event`). It read all 309 fragment scans of the four
  files.
- The **survey scan** is the MS1 scan of the same polarity before it in scan
  order. On the same files the precursor m/z is in that scan, inside the
  isolation window, for 309 of 309 fragment scans, within 0.2 mDa.
- The **recorded master scan is not that scan**, where there is one. On the
  two method-driven files it is one or two survey scans earlier for all 184
  dependent scans - the scan the instrument chose the precursor from, which
  the scan before the fragmentation has already replaced. Scan order is
  therefore the one rule that reads both kinds of file alike, and a parent
  taken from the master scan would disagree with it on every file that
  records one.

**An item's window spans every scan type.** Every MS2 read selects within
the window of the item it is asked through. A manual acquisition records its
MS1 scans first and its fragment scans after, so a window taken from the MS1
scans holds none of them: 0 of 66 and 0 of 59 on the two manual files, and
88 of 92 even on the interleaved ones, whose last fragment scans follow the
last survey scan. That is how a stepped-energy file once read as MS1 only
(#2066, shipped in v1.8.0: `get_acquisition_window`, and
`fix_acquisition_window` for the items written before it). Whatever gives an
item a window from here on - a stream's own scans in phase 4, a recipe's cut
in phase 6 - has to keep the fragment scans read through that item inside
it. The scripted acquisition of `test_manual_ms2_acquisition.py` pins the
reader's half without a site file.

**MS2 parts, as built** (first cut, 2026-10-05; unconditional since
2026-10-14). An MS2 stream is left with no parent item to be reached through
for one of two reasons, and they are not handled alike:

- **The file recorded no MS1 scans** (#2068). It used to be refused at
  conversion. It is now stored as a blank measurement is - an empty peak
  store, on the time axis of every scan it has, and no instrument config -
  and its census, which holds no MS1 stream, is what tells it from a blank.
  It needs no chemistry: a chemistry is what MS1 peaks are calibrated,
  matched and assigned under, and it has none. So where nothing binds it, it
  does not park. It is filed as an MS2 part (below), and is `done`. An
  ambiguous name - tokens of two modes of one polarity - is not "nothing
  binds it" but a configuration to fix, which no binding stands in for
  (5.3): such a file parks as any file does, since re-processing and
  processing on request refuse that name before they ask what a file holds.
- **Nothing binds its MS1 scans.** A manual acquisition names no method, so
  no method binding can ever be learned for it (5.3), and without a filename
  token it parks, MS2 scans or not, until a token or a person gives it the
  chemistry its MS1 peaks need - which only a person can say - and its MS2
  data is read through the bound item from then on. Decided 2026-10-14: no part is filed for such a file meanwhile, and
  neither rule is a setting.

An MS2 part is one ACQUISITION item per polarity that holds fragmentation
scans, with no ionization mode and no rung, in the day's
`"<date> MS2 acquisition (no chemistry)"` batch of the instrument's
acquisition dataset. The item covers the whole acquisition in its polarity,
so today's MS2 routes read every (precursor, activation) group through it,
and the SDK finds it as it finds any sample.

- **A name no chemistry's batch can have.** A bound batch is named
  `"<date> <mode name> acquisition"`, mode names are free text, and the
  batch's natural key is its dataset, name and polarity. Sharing a name, a
  day's bound samples and MS2 parts would share a batch, and whichever came
  first would set its target collections. Every bound batch's name ends in
  " acquisition"; the MS2 batch's does not.
- **Its status.** Why nothing bound the file is left out - most such files
  carry no token - but what a person may want to fix is kept: an
  acquisition record naming a chemistry no mode answers to, or a chosen
  chemistry that binds the file no longer.
- **Processed again** by Re-process or on request, it goes through with no
  modes of its own and is filed again, the method rung on or off: its one
  sample has no mode, which is otherwise what refuses a file there.

- **Replaced, not kept.** The part is the pipeline's own, and a run clears
  what an earlier run left before it files, as it does before it makes a
  bound file's samples (`clear_earlier_run`): filing again replaces the
  part, and re-processing the file once a token or a method binds it
  replaces it with the bound item. A
  file bound from the start is not filed at all: it gets its mode's item,
  which skips calibration, matching and assignment for having no peaks.
- **A bound polarity with fragmentation scans alone keeps its item**
  (#3604). A file whose MS1 scans are all of one polarity and whose
  fragmentation scans include the other is stored with both, as the reader
  counts every scan's polarity, and a binding that answers both makes an
  item of each. The other polarity's item is how its fragmentation scans are
  read, so it stays, and no MS2 part is filed for it. Its MS1 reads find no
  scan in the whole file. Matching passes it over by the census, as it
  passes over a blank: a sample whose file's census holds streams and no
  MS1 stream of its polarity is skipped with that reason
  (`census.holds_no_ms1_scans_of`), in a batch and on its own. A file with
  no census is matched as before. The ingest pipeline holds it back the
  same way (#3823, #3824): it is not calibrated through, matched or
  assigned, the file is calibrated through its other sample when that one
  has a calibration collection, and the file ends `done` once its other
  samples are matched, with a sentence naming the polarity.
- **TIC.** An item's TIC is that of its MS1 scans. One with no MS1 scan takes
  the TIC of the scans it has, which says how much signal it holds and is
  comparable only among such items.
- **Read from the census, never from the file** (`process/census.py`). A
  file with no census says nothing either way, and parks as before. The
  MS1 reads of a sample - its spectrum, its peak timeseries, the MS1
  centroids - answer empty on the census too, so that only such a sample
  does: a selection of an MS1 sample that holds no scans still fails. Its
  per-sample export reads its store back on the axis it was written on,
  every scan.

**Still open** (decision 6): whether each (precursor, activation) stream
becomes an item of its own, so that a stepped-energy acquisition is a batch
of its steps. The first cut is one item per polarity because that is what
the MS2 routes and the SDK already read; nothing in it stands in the way of
the finer one. A fragment peak list per stream, which would let an MS2 part
be matched, is the same question from the store's side (4.3).

### 4.3 Storage and computation

- **One peak store per file stays.**
  - Today's per-peak `polarity` variable generalises to a per-peak `stream`
    label.
  - The time axis gains a per-scan `stream` label.
  - Sum signals become per stream.
  - A composite adds a per-peak `composite` mask: whether the peak's own
    segment owns its m/z under the stitch map (4.5). The composite's peak
    list is its segments' rows with the mask set, and its sum signal is
    its segments' sum signals cut at the map's boundaries. Nothing is
    rescaled: a peak's intensity is what its segment measured.
  - **The segment index is stored and shown** (asked 2026-10-06). Every
    peak and every scan already carries its stream label; the stitched
    sum signal carries the segment index per sample too, and the spectrum
    and peak-listing routes return them, so the sum spectrum view can draw
    each segment in its own colour with the boundaries of the map, and the
    peak table can show a peak's segment.
- **Peak detection loops over MS1 streams instead of polarities.**
  - Today's loop is `_extract_peaks_for_polarity`.
  - Scan selection gains a stream predicate, next to polarity, time and MS
    order, in `OpenTFRawBackend._selected` and `ScanSelector`. The predicate
    is the scan event, which the reader takes from the scan index beside the
    segment number; where a file records none, it is the filter. As built
    (#2278) it is the stream's key, compared with the key of every scan: the
    one function that keys the census also answers the selection, so a stream
    the census names is exactly the scans selected for it, and a reader reads
    the keys once per open file. A key the file holds no stream under is
    refused as such, with the keys the file does hold, and not read as an
    empty selection - which the code above the reader takes to mean a
    polarity the file does not carry. Anything that stores a key and reads
    with it later has to expect that: a key is a name, and it can go stale
    with what else the file holds, with the backend that rendered its filter
    and with the version of the code that keys. It also selects only under
    the backend whose census reported it.
- **Per-peak timeseries are filled with a per-scan stream mask.** This also
  removes today's normalisation of a polarity's rows over the axis of both
  polarities in `load_peak_timeseries`.
- **The first-scan outlier rule compares the first scan with scans that
  measure what it measures.** A selection that names a stream compares it
  with the other scans of its own stream (#2278) - only that stream can lose
  it. One that names none compares it with the other scans of its MS order
  and polarity. On a single-polarity MS1 file the two are one comparison,
  and on such a file it is the rule as it always was.

  The selection that names no stream at first kept comparing the first scan
  with every other scan of the file, because changing what the default
  selection returns makes the stores of the files it changes stale
  (`check_stored_scan_axis`). That rule dropped an ordinary first scan
  wherever most of the other scans measured something weaker. In the corpus's
  polarity-switching file, the first scan equals the median of its own
  experiment and is sixty times the file's median only because the other
  polarity's scans are that much weaker. In most MS2 files the fragmentation
  scans carry 100 to 10,000 times less ion current than the MS1 scans and
  outnumber them: 13 of the corpus's 20 MS2 files lost their first MS1 scan,
  each within 0.97 to 1.03 times the next MS1 scans (two at 1.9 and 2.7
  times). The rule was changed for that, and the stores of the files whose
  selection changed go stale once. Every read that divides a pooled store's
  sums by the file's scans checks the store's axis first
  (`stored_scans_per_peak`), so such a store is refused rather than averaged
  low: the peak listing and the batch alignment refuse it and ask for its peak
  detection by name. Matching and the sample's spectrum do not divide the
  stored sums that way, so they neither refuse it nor queue its rebuild, and a
  sample already matched is not read again; a re-processing therefore checks a
  pooled store the same way and detects the peaks of a file that has outgrown
  it before calibrating and matching it (`process.peaks.outgrown`);
  `rebuild_stale_peak_stores` rebuilds those files in place, keeping their
  samples (`docs/maintaining.md`, "Peak stores a file has outgrown"). Cached
  averaged profiles moved to generation 6 with it, since one averaged before
  can lack the first scan.

  **Below five times, the bound is the first scan's own experiment.** The
  rule's factor of five left a tail. On one customer instrument's 92,600
  acquisitions, over six months and a dozen methods, first scans stood
  anywhere from 1.05 to 25 times the median of their experiment's other
  scans, those agreeing to a percent or two among themselves. Some methods
  open nearly every file high: one by a median of 21%, one by 89%. The 5x
  bound left 494 first scans at four to five times the rest, plain spikes in
  every peak timeseries of their files. The rule now also leaves out a first
  scan that stands 1.5 times above both the median and the very next of its
  own experiment's scans (the same filter, segment and scan event), and ten
  robust standard deviations above them (`mascope_thermo.first_scan`). The
  spread keeps a moving signal's first scan, the next scan keeps a signal
  that opens on a plateau, and the experiment keeps a rarely run
  experiment's first scan from being judged by another's. The floor of 1.5
  sits above the broad 5-40% shoulder of the methods that open high, where
  any bound would keep the first scan of one file and leave out the next. The
  five-times test stays as it was, so no scan it left out comes back. On
  those acquisitions it left out 3,188 first scans and the new test 4,669
  more; applied to each file's second scan as a control, the rule left out
  one of 92,620, a spike of its own. Profiles moved to generation 7.

  **That the rule stays a rule about the file's first scan is a choice the
  files in reach support and do not prove.** The other reading - leave out
  the opening scan of every stream that opens with an outlier - selects the
  same scans on every file measured:

  - **On the corpus,** the eleven files that show the outlier each hold one
    stream, and neither multi-stream file shows it anywhere: their first
    streams open at 0.99 and 1.00 of the median of their own other scans,
    and their ten later streams at 0.71 to 1.29 for nine and 2.85 for one.
  - **On 641 files of one other instrument,** acquired over two days: one of
    its three single-experiment methods, a negative range that leaves the
    reagent ion out, opens with the outlier in 27 of 134 files, at up to 9.6
    times, and the other two never do. None of its 239 multi-experiment
    files shows it at the opening of any stream, the first included: 688
    openings, none above 1.21. Fifty-two of those files run reagent-free
    negative windows as their third and fourth experiments - the kind of
    scan that opens an acquisition with the outlier one time in five - and
    there those open between 0.97 and 1.02.

  So where the outlier has been seen, it is at the start of an acquisition,
  and an experiment that comes later has not been seen to open with it. If
  its cause were the gain control having no earlier scan to go by, each
  experiment would start the same way, and on these files none does. That
  is support and not proof: the later windows are not the method that shows
  the outlier on its own. What would settle it is a multi-experiment file
  that does show it, at one opening or at several; the place the other
  reading would matter is a short later stream, whose opening scan then
  outweighs the rest of its average. Until then the reading chosen leaves
  out less, and leaves every later stream as it reads today.

  The same 641 files show what the file-wide comparison costs a
  multi-experiment file. All 53 positive ones of four experiments lose an
  ordinary first scan to it: 5.7 to 6.0 times the median of the file's
  other scans, and 0.97 to 1.01 of its own stream's. Those are the
  composite files of 4.5: each opens with a short reagent scan, and
  measured against analyte windows that read many times weaker it was
  being dropped as an outlier.
- **The instrument function is fitted per stream, always.** Today's fit is
  one per file, on the file's whole summed signal: up to a hundred of the
  brightest peaks, their width against m/z, an inverse-square-root model for
  Orbitrap and a rational one for TOF, stored as a row keyed by instrument
  and method file that peak detection, matching and calibration read. A
  stream's fit is the same procedure on the stream's own summed signal, the
  signal its peaks are picked from. A single-stream file has one stream and
  one fit, so it stays byte-identical; a split file gets one fit per stream,
  and the signature becomes the one place that declares what changes the
  peak shape - anything that enters it gets its own fit for free. A stream
  with too few peaks to fit takes the fit of a sibling stream with the same
  analyzer and resolution, else the file's, and says so. The row's identity
  gains the stream key beside instrument and method file; the instrument
  config listing and the delete by id (#2156) follow. When phase 4 reaches
  dual-polarity files, each polarity gets its own fit instead of one fit over
  both summed together, which is a correction rather than a cost.
- **m/z calibration moves to the stream.**
  - The Orbitrap apply scales only that stream's peak rows and sum signals.
  - A segment short of anchors takes the fit of the nearest segment in m/z
    of its polarity, and its quality block says so (decision 5, revised
    2026-10-06; 4.5).
  - `sample_file.mz_calibration` keeps a copy of the primary stream's fit
    until every reader has moved.
  - This removes the per-file hazard in section 2.1.

  **As built** (#2332), for a file whose peaks are detected per stream,
  which is where two streams of one polarity exist. Every other file is
  calibrated by one factor, byte for byte as before.
  - *The record.* An Orbitrap calibration is one factor, and the file's
    record keeps the file's own under `par.calibration_factor`. It gains
    `streams`: by stream key, the factor of each stream a fit named
    (`mascope_signal.mz_factor`). A reading of one stream goes by that
    stream's factor, and a stream the record does not name, like a reading
    of the file as a whole - every scan of a polarity pooled, an MS2 scan -
    by the file's. A record with no `streams` reads as it always did.
  - *The file's own factor* is, for a fit made stream by stream, the median
    of what every calibrant kept asks for: its target over its m/z as the
    instrument recorded it. There is no primary stream to copy, and a
    pooled reading wants the factor of the pool.
  - *The readers.* A stream's sum signal, its scans, its averaged and
    per-scan centroids and the m/z a peak timeseries is read back at all
    take the stream's factor (`get_sum_signal`, `load_signal`,
    `get_orbi_centroids`, `get_orbi_centroids_per_scan`,
    `get_peak_timeseries`). The per-scan centroids of every stream at
    once (`/api/samples/centroids`) put each scan on the factor of its own
    stream, looked up by its scan number, and say which factor that was.
    A stitched signal places each run by its owner's factor, and the name
    it is cached under carries the factors, so a file calibrated again is
    not handed a signal stitched before.
    Detection places a peak by its stream's factor when it draws the
    `composite` mask, and reads the overlaps as the instrument recorded
    them (4.5). It goes by one read of the record throughout: its
    centroids are placed by that record and what each stream recorded is
    the same factor taken off again, so a calibration applied to the file
    while it runs is no part of what the store keeps as read.
  - *The apply.* Each stream's peak rows are placed at what the stream
    recorded times its new factor. The store keeps each row's reading for
    that (`mz_recorded`, written at detection; a store detected before is
    given it at its first calibration of streams apart), so nothing of one
    calibration is left in the next. A fit that names no stream - a reset,
    a fit made before the file was detected per stream - moves the whole
    file as one. The cached signal of a stream moves by that stream's new
    factor over the one the record holds, and names its stream in an
    attribute; a stitched one, which names none, is removed and stitched
    again on demand, and so is a cached signal that does not say whose it
    is. Which way an apply goes is the store's to say, and where a cached
    signal sits is the record's: a record that names streams over a store
    since detected whole, or gone, is applied to as one, and each stream's
    cached signal then goes from its own factor to the file's new one,
    which is what the record written says every stream reads by.
  - *A signal made across an apply is not kept.* An apply holds the file's
    calibration lock from its first write to the record it writes last. A
    sum signal of a raw Orbitrap file is cached under the same lock, and
    only if the record still holds the factors it was placed by; otherwise
    it is made again (`_write_cached_sum_signal`). Without that, a signal
    averaged while an apply ran was cached on the old axis after the apply
    had moved or removed what was cached, and stayed there.
  - *The store's axis keeps its order.* The store finds a row by its m/z,
    and its rows stay in the order they were detected in. Two streams read
    one ion a fraction of a ppm apart, so moving each by its own factor
    carries one reading past the other about as often as not. The rows of
    the composites keep the m/z their calibration gives them, and a reading
    the composite leaves out gives way: it is set beside the row it would
    have passed (`mascope_signal.peak.rows_set_apart`), off by how far the
    two streams disagree about that ion once both are calibrated. Its
    place is then not its reading, so whatever needs the reading takes it
    from the store (`mascope_signal.compute.recorded_mz`): the fit of its
    stream, which would otherwise be moved by that disagreement where the
    row is a calibrant, the next apply, and the read of its timeseries
    from the raw file. Two rows
    of composites pass each other only across a boundary of the map, or, in
    a file of two polarities, where an ion of each lies within the
    difference of two factors; the later one is then moved by that
    difference, and the apply logs how many and how far. Sorting the store
    instead would leave nothing displaced, at the price of rewriting every
    array of it on each calibration; it is the fix if such a file matters.
  - *A file of two polarities* is still calibrated by one sample's fit at a
    time (2.1, #2153): the fit names the streams of its own polarity, and
    the other polarity's go by the file's factor, as every row did.
- **Existing multi-stream files stay as they were processed.** No rebuild
  script: rule 1 of 9.1 applies, and an explicit re-process of such a file
  re-cuts it under the rules then current, stitched where its ranges make
  a composite. The maintenance script once planned here is dropped.

**As built** (#2279), for the store, behind
`backend.composite_scan_streams`. The setting is named for where the cut
ends, the composite of 4.5, and this step is the part a stitch needs first:
each stream's peaks detected over its own scans. It says "per stream"
throughout, because nothing here cuts a file into items, and it writes no
`composite` mask: that is the stitch's, which step 4 added on top of it
(4.5).

- **Only a per-stream store says anything about streams.** A file with one
  MS1 stream in each polarity is detected and stored the same, to the byte,
  whichever way the flag is set: pooled, as before, but for two rows of a
  file whose polarities tie (the bullet on a pooled store below). A file
  with more than one in a polarity is detected per stream as a whole: every
  MS1 stream of it gets its own peak list, the only stream of another
  polarity included, so that no peak of such a file is left without one.
  Since #2297 "more than one" counts what the streams measured and not the
  streams: a polarity whose streams are one experiment run again counts as
  one, and its file is detected whole (4.5).
- **Labels are indexes, and the keys are in the store.** Each peak carries
  `stream` and each scan `scan_stream`, both an index into the keys the
  store's `streams` attribute lists - a key of eighty characters on every
  peak would be most of the store. `peak_store_streams` reads them,
  answers nothing for a pooled store, and refuses a dataset that carries
  only part of them: read as pooled, a per-stream store's peak would be
  filled over the scans of every stream.
- **The m/z axis stays one axis, strictly increasing.** The store finds a
  row by its m/z, and two streams are two averaged spectra on that axis:
  two of their centroids can land on the same double. They do: detected
  per stream, one corpus file of eight streams has 111 of its 57,564 rows
  on an m/z another stream already holds, far more often than chance allows
  at that density. A tied row is set `2**-40` of its m/z above the one
  before it, about a part in a trillion, which no tolerance in the pipeline
  can see. That is more than the one float that would tell two rows apart,
  and on purpose: an Orbitrap m/z calibration multiplies the stored axis,
  cumulatively, and a rounded product can fold two neighbouring doubles
  back onto one - a rescale by -5 ppm does it to 62.0 and the float above
  it. Rows some thousands of floats apart keep their relative distance
  through a rescale, and its rounding can cost a pair one float at a time.
- **A pooled store of two polarities follows the same rule.** Its two
  polarities are two averaged spectra on one axis as well, and a centroid of
  each can land on the same double (#2288). The later row, the negative
  polarity's, is set apart in the same way where the store is built. A file
  of one polarity is one spectrum, which does not tie with itself, so its
  store is what it was. A pooled store written before that can still hold
  two rows at one m/z. It loads since #2280, its weak and satellite peaks
  left out by position, and a fill finds the kept peak of a pair. Where both
  peaks of a pair are kept, whatever reads it by m/z fails until the file's
  peaks are detected again.
- **The rule makes such a pair readable, and no more.** What its two rows
  hold is a pooled store's, not each polarity's own. A pooled fill reads the
  file over every scan and scales what it reads to the row's own sum, so
  each row holds values on the scans of both polarities, in the proportion
  the two polarities have to each other. With the ion at 40 on the positive
  scans and 100 on the negative ones, the positive row reads 11.4 and 28.6
  and the negative row 28.6 and 71.4. Nor does a read by m/z take a
  polarity: `load_peaks` narrows to one on the time axis only, and matching
  takes the row nearest its target, so which row of the pair a target is
  matched to goes by the side of the pair it falls on and not by the
  sample's polarity. None of that comes with the tie. It is what a pooled
  store does wherever both polarities hold an ion within the reader's 5 ppm
  of one m/z, and a tied pair is only the one that could not be read at
  all. It is pinned under the pooled tests so that a change is made on
  purpose.
- **A peak holds values only on the scans of its own stream.** Its
  timeseries is read back over them, normalised over them and scaled to its
  sum; on the other streams' scans it holds nothing, because the instrument
  was measuring something else then, which is not a zero. Its sparsity is
  the share of its own stream's scans it is absent from. The scan axis is
  checked per stream, so a store one of whose streams the file no longer
  reads back is refused for the peaks of that stream.
- **A stored key that names nothing any more is a stale store.** The store
  lists its streams by key and is read back by key, which makes it the
  first thing to store a key and read with it later (above). Where the file
  no longer holds a stream under one, the reader refuses, and the store
  turns that refusal into the stale-store error it raises for an axis that
  no longer lines up. So the refresh that meets it queues the rebuild, as
  for any stale store, and the rebuild keys the file's streams afresh. Left
  as the reader's own error it would be a fault nobody's rebuild answers.
- **Satellites are judged within a stream.** A sidelobe belongs to a strong
  peak of its own spectrum; judged over the whole axis, a real peak of one
  experiment would be read as the sidelobe of another's.
- **The record beside the file is the decision, and a rebuild never
  writes it.** The file's first conversion decides whether its peaks are
  detected per stream and records that in `.props` (`peaks_per_stream`:
  true, false once it has been decided against, absent where nobody has
  decided, which is every file so far). A rebuild of the store - the
  stale-axis repair, a re-run of peak detection, the maintenance refit - is
  handed no decision: it goes by the record and leaves it as it is.
  Otherwise switching the flag would take a pooled store apart by stream,
  or pool a per-stream one, under samples that already exist, which is rule
  1 of 9.1 broken from underneath. Only an explicit decision changes the
  record, and the re-process of step 8 is where one is made (#2328): it
  hands detection the setting as it is at that moment, for the files where
  that can give another store than the one they have. It is written
  before the store, so that a store whose write is cut short is rebuilt the
  way it was being built.
  - **Two processes detect a file's peaks, never at once.** The converter
    runs every other detection; a re-processing runs its own in the backend,
    because it needs the store before it makes the file's samples and the
    converter answers over a socket whenever it is done. A detector reads
    the record when it is made, so a rebuild that read it before a
    re-processing wrote it would write the store of the old record over the
    store of the new one. A detection therefore holds a lock of the file
    from its read of the record to the last write of its store
    (`mascope_file.io.peak_detection_lock_path`), whichever process runs
    it.
  - **The decision holds where a rebuild finds nothing to detect apart.**
    Under another reader or another keying a file can read back one stream
    in each polarity. The store is then rebuilt pooled, readers go by the
    store, and the record stands: once the file reads back its streams the
    store is per stream again. A rebuild that wrote what it found would
    have recorded pooled there, for good, with no one having decided it.
  - **It lists no streams.** The keys a store's labels index are the
    store's own `streams` attribute. A second list beside the file would
    disagree with it exactly where the ordering matters, between a record
    written and a store whose write was cut short, and anything that paired
    the file's list with the store's labels would be wrong there.
  - **A file nobody has decided for, with nothing to detect apart, gets no
    record,** so the `.props` of a single-stream file is what it was,
    whichever way the flag is set.
- **The streams to detect are asked of the file, not of `.props`.** The
  census there was taken by the reader of the day the file was converted,
  and a stream's scans are selected by a key today's reader computes.
- **Asked for per stream, a file's streams have to be read.** The
  converter's own census is best-effort and never costs a file, because
  nothing is processed by it. Detection's decides how the file is
  processed, so where it cannot be taken the detection fails and says why,
  at a first conversion and at the rebuild of a per-stream store alike.
  Detected whole instead, a file of several experiments would get the
  pooled store the setting exists to prevent, with nothing to show for it,
  and a file of one experiment cannot be told from it while its streams
  are unread. With the flag on, then, every conversion of a raw Orbitrap
  file depends on this read. It is one trailer per scan: under 2 ms on the
  median corpus file, 70 ms on the longest, of 1,486 scans, and it failed
  on none of the 187.
- **No eager timeseries yet.** An item of this cut covers its segments
  whole, and their sums peak detection has already measured; the timeseries
  stay lazy. They become eager with windows (6.3).
- **What the steps after this one meet in a per-stream store.** Three
  things, each right for what is built and each a consumer's to settle:
  - **A stream's cached sum signal answers before the reader is asked.**
    `get_sum_signal` caches a stream's signal under its key and serves the
    cache first, so it answers under a key the file no longer holds a
    stream under, where every other read refuses and the store beside it
    reports the same key stale. It is the signal of what the key named when
    it was cached. The stitched sum signal of step 4 is the first thing to
    read by key what was cached by key, and it asks the reader for every
    key before it serves anything (4.5).
  - **A read that pairs the store's scan axis with a file-wide read refuses
    the file.** The per-scan peak export does: it reads the TIC file-wide
    and checks its scans against the store's. Where the first-scan rule
    drops a scan file-wide that the per-stream rule keeps, the two differ
    by that scan - on the corpus's positive composite file the store's axis
    holds 14 scans and the file-wide read 13 - and the export refuses with
    the stale-store message, which asks for a rebuild. No rebuild repairs
    this one: the store is right, and the export has to read per stream
    (step 6). It does since #2329: `get_stored_tic_per_scan` reads the
    TIC of a per-stream store's scans stream by stream, as its axis was
    built, and file-wide for a store detected whole.
  - **`load_peak_timeseries` takes no stream.** It resolves an asked m/z
    to the nearest kept peak, of whichever stream. Where two streams hold a
    peak at one m/z, the row that kept the m/z answers and the other, set
    just above it, is not found by that m/z. Consumers pass the m/z of rows
    they hold - the one route that passes a client's m/z resolves it on the
    listed peaks first (#2307) - and step 6 is where they start asking by
    stream.
- **What stays per file for now:** the `tof` coordinate, which only
  orders peaks along the axis. ~~The instrument function~~ - moved to the
  segment by step 7, as the m/z calibration was (#2332):
  - **As built** (`mascope_signal.instrument_func.streams`). A file
    detected per stream is fitted once per stream as well, when its peaks
    are detected, on the stream's own summed signal and at the settings
    the file's fit is made at; the file's own fit is still made at
    conversion and keeps its row, which is what a store detected whole
    reads, and a file's blank check goes by. A stream's peaks have their
    areas integrated under its own peak shape (the Orbitrap reader reports
    each centroid's resolution, so the shape is what detection takes of
    the fit). A stream with too few quality peaks to fit takes the fit of
    a stream of the same analyzer and resolution setting - of its own
    polarity first, then the nearest in m/z - else the file's, and its
    record says which and quotes the reason.
  - **Where it is kept.** In the peak store's attributes, beside the
    stitch map and keyed by stream as the calibration's factors are
    (`instrument_functions`): each stream's resolution coefficients and
    peak shape, how it came by them, and the file's coefficients. Detected
    and stored together, a rebuild of the store fits them again with it,
    and no row of the database changes: the instrument config listing
    still lists the file's fit. A store detected before them carries none,
    and is read by the file's function until the file is processed again.
  - **Who reads it.** `read_instrument_functions` takes the polarity or
    the stream of the peaks it is asked for: one stream's peaks go by that
    stream's function; a stitched polarity's by the function of the stream
    that owns each m/z under the map, its run placed on the file's axis by
    that stream's calibration factor (`SegmentResolution`); a read that
    names neither, and any store that cannot say, by the file's. The
    calibration's overlap filter asks by stream, the batch alignment, the
    batch peaks and the mass gate of peak assignment by the sample's
    polarity. The file's processing detail states each range's resolution
    at m/z 200 beside the whole file's
    (`process.status.stream_widths_note`).
  - **Measured** 2026-10-15 on two four-range files of the test set, one
    of each chemistry: every range fitted on its own, on 11 to 49 peaks.
    The ranges read 120,700 to 123,000 at m/z 200 where the whole file's
    fit reads 120,800 (nitrate), and 119,900 to 124,900 where it reads
    121,200 (uronium): a few per cent, the reagent scan and the low window
    the sharpest in the uronium file.

### 4.4 `acquisition_stream`

| Column | Meaning |
|---|---|
| `stream_id`, `sample_file_id` | identity |
| `stream_key`, `epoch` | unique per file, and a name there only: the same experiment can be keyed differently in another file of its method (4.1) |
| `signature_key`, `scan_segment`, `scan_event` | the stream's identity across files: what it measured, and the experiment's segment and event number in the method; the last two NULL where the file records none. Which of the three a consumer compares is the consumer's own (4.1) |
| `signature` (JSON) | the parsed key fields; a composite's holds its polarity and MS order, and `composite: true` |
| `acquisition_params` (JSON) | the attributes of section 4.1 as the census samples them from the stream's scans, with their variation; what the stitch rule and the repeat guard read; NULL on a composite |
| `parent_stream_id` | MSn to its MS1 parent |
| `composite_stream_id` | a segment's composite; NULL on a composite itself and on every stream of a file that has none (4.5). The reference carries the file, so a segment points at a composite of its own file |
| `stitch` (JSON) | on a composite: its own polarity's part of the map as the peak store records it - the rule, the runs of m/z with each owner named by its stream key, whether the rule or a layout drew them, and the map's notes; NULL elsewhere |
| `scan_count`, `blocks`, `t_first`, `t_last` | census; NULL on a composite, which has no scans of its own |
| `instrument_function_id` | per-stream fit |
| `mz_calibration` (JSON) | per-stream calibration |
| `ionization_mode_id`, `binding_source`, `binding_state`, `binding_evidence` (JSON) | the chemistry binding (section 5). The detector's evidence is built on the file for now, `sample_file.binding_evidence` per polarity, since TOF and parked files have no stream rows (5.4) |
| `state`, `state_detail`, `state_updated_utc` | processing state (section 5.6) |

A composite is a row like any stream, with no scan event of its own and
its segments pointing at it, so an item points at one stream whether or
not that stream is stitched. A stream carries a census and no map; a
composite carries the map and no census, and a check pins the two shapes,
so a reader tells them apart by whichever it looks at first.

`sample_item` gains a nullable `stream_id`. NULL means today's semantics, so
every existing item keeps its meaning. The reference carries the file, so
an item points at a stream of its own file. Copy and move carry it.

**Rows for every file** (decided 2026-10-07). Once the step that writes
them is in, every raw Orbitrap file whose census is read gets one row per
stream and, where a polarity is stitched, one composite row its segments
point at; a polarity with a single stream gets that one row, and its item
points at it, which means what the polarity has always meant. Rows are
data no consumer reads before step 6, and writing them only behind the
flag would leave step 6 with two code paths. NULL says the item spans
every MS1 scan of its polarity, by meaning and not by date: an item made
before the table existed, one of a polarity pooled from several streams,
and one of a file with no census all carry it.

**As built** (#2282), the table and the column, with nothing writing them
yet:

- **The columns a census gives, and the two a composite needs.**
  `stream_id`, `sample_file_id`, `stream_key`, `signature_key`,
  `scan_segment`, `scan_event`, `signature`, `acquisition_params`,
  `scan_count`, `blocks`, `t_first`, `t_last`; `composite_stream_id`, a
  segment's composite; and `stitch`, on a composite its own polarity's
  part of the map with each owner named by stream key (the table above).
  The fits, the binding, the state, `parent_stream_id` and `epoch` arrive
  with the steps that write them, each in its own revision.
- **A composite carries no census** (settled in the review of #2282). It
  has no scans of its own, so `signature_key`, `acquisition_params`,
  `scan_count`, `blocks`, `t_first` and `t_last` are NULL on it, and
  "taken from the file" stays true of every value in them; its `signature`
  holds its polarity. The check `census_or_map` pins both shapes, and
  `not_its_own_composite` what it says. A composite is no segment: the
  same check refuses a map on a row that points at a composite.
- **One row per (file, key).** The key is a name within its file (4.1), so
  the uniqueness is per file and the identity columns carry no constraint.
  A composite's key is `composite <polarity>`: it selects no scans, names
  the row in its file, and comes out the same on every run.
- **Both references carry the file.** `(sample_file_id, stream_id)` is
  unique on the table, and the item's reference and the segment's
  reference are on that pair, so neither an item nor a segment can point
  into another file; a NULL `stream_id` leaves the pair unchecked, so
  every existing item is as it was.
- **Nothing is written for what already exists, and nothing ever will be
  (9.1).** An item made before the column reads NULL and keeps reading
  NULL.
- **A rebuild updates a file's rows in place** (settled in the review of
  #2282), matched on (file, key): a stream keeps its id, and whatever
  points at it still does, a person's copy included - a bind and a
  process-on-request rebuild a file that has a person's sample, removing
  only the pipeline's own items, so the rows cannot be deleted and
  re-inserted there. A row the new census no longer gives is deleted
  unless an item still reads it, which the database refuses: such a row is
  kept, and the file's processing detail names it and the item, until the
  item is gone. A stream row goes with its file.
- **An item does not go with its stream, and cannot lose it either.**
  `sample_item.stream_id` has no ON DELETE action: SET NULL would turn the
  item silently into one over the whole polarity, and CASCADE would delete
  a sample because a description of its file was rewritten. The same for
  a composite and its segments: `composite_stream_id` has no ON DELETE
  action, a composite goes with its file or when the new census no longer
  gives it, its segments unpointed first, and a composite deleted on its
  own under its segments is refused.
- **`sample_view` does not carry the column yet.** The view's columns reach
  every client as they are, so the stream joins it with the consumers that
  read by it, not before.

**As built** (#2283), the rows and the item's pointer, read from the store:

- **The rows are made from the file's own census, read when they are
  written** (settled in the review of #2283). A raw Orbitrap file is read
  for its streams at item creation with the reader of the day, as peak
  detection reads it for a per-stream store's keys, so the rows and the
  store rest on one reading and a store whose keys the file does not read
  back now is simply stale; the census stored at conversion keeps serving
  the status and the binding. Any other file has only its stored census,
  which names rows where it carries the streams' identity (`signature_key`,
  #2273); a census written by a released version carries none and names no
  rows, so such a file's items read nothing, as every item did before.
  `process.streams` then reads the store's stream keys and stitch map
  (`peak_store_streams`, `peak_store_stitch_map`) and writes one row per
  census stream and one composite row per polarity the map stitches, its
  segments pointing at it and the map on it with its owners named by stream
  key and the notes that concern that polarity.
- **A stale store does not stop the run.** A per-stream store whose keys
  the file does not read back now, or that carries no map, is taken as
  pooled for the rows - no composite, and the items pointing at a single
  stream or nothing - and every status from the items on says so: its
  peaks are detected again when a match meets it, and the next processing
  writes the composite. Nothing in the app refreshes a stored census, and
  the pipeline does not run peak detection, so a refusal here would have
  told the person to do what does not help.
- **A row keeps its id across a rebuild**, a composite's under its own
  key (`composite <polarity>`), so whatever points at it still does; a row
  for a stream or a composite the file no longer holds is deleted, its
  segments unpointed first - unless an item still reads it, a person's
  copy for one. Such a row is kept as it is; the composite it points at is
  kept with it where the file no longer has that composite either, and
  said to be kept for its segment, while a kept segment whose composite
  the file still has is unpointed, since that composite's map no longer
  names it. Every status the run records from the items on names a kept
  row and the sample, by its id - what the API, the SDK and a sample's
  address speak, where a batch's name may belong to people who cannot list
  the file. A composite row carries no census (4.4 above) and a stream row
  carries the attributes the census sampled, as `acquisition_params`.
- **A sample moved by hand to another file or polarity reads nothing
  again.** `update_sample_item` clears `stream_id` with a changed
  `sample_file_id` or `polarity`, as it clears the provenance with a
  changed mode: the stream was a stream of the old file and polarity.
- **Each polarity's item points at the row it reads:** the composite where
  the polarity is stitched, else the polarity's one stream, else nothing -
  a polarity pooled from several streams, or a file with no census, gives
  an item over every MS1 scan of its polarity, which is what NULL says. An
  item's name, batch and window are unchanged: they are its polarity's.
  Its TIC is its polarity's as its sample reads it (#2329,
  `get_sample_tic_per_scan`): where the store stitches the polarity, over
  the scans of the polarity's streams, each as its own stream selects
  them - the scans the store's axis holds, and the ones the item's peaks
  were detected over. Read polarity-wide, a composite file that opens with
  a reagent scan loses that scan to the file-wide first-scan rule, and its
  TIC with it; the store decides which read it is, and a stale store is
  read as a pooled one, as its rows are. Only the models the pipeline and
  the copy build can name a stream (`StreamItemCreate`); a request cannot,
  and a stream of another file is refused. A copy reads what its source
  read.
- **The processing detail says stitched** for a polarity whose streams the
  store stitched, where it said pooled; a polarity the store pools is still
  said to be pooled.
- **What NULL means, and what a hand-made item reads** (decided in the
  review of #2283, for step 6). NULL says the item spans every MS1 scan of
  its polarity, by meaning and not by date: an item made before the table,
  one of a polarity pooled from several streams, and one of a file with no
  census all carry it. On a per-stream store there is no such peak list,
  so a NULL item there reads the lists of every stream of the polarity
  together, overlaps included, which is what the pipeline's item of a
  stitched file reads too until step 6. Step 6 gives a hand-made item the
  stream of its file and polarity the way the pipeline does, so that a
  person's sample and the pipeline's of one file and polarity read the
  same spectrum; NULL then stays only where there is no stream to read.
  - *As built* (#2329). The bulk create gives an item made through a
    route the row the pipeline's item of its file and polarity would be
    given now: what the file's census and store say decides which
    (`item_stream_keys`), as for the pipeline's item, and the row is
    looked up among the ones the file has (`read_item_streams`). It
    writes none. The rows are the pipeline's to write, under the claim
    that keeps two runs off one file, and a second writer in a request
    would race it for the same keys. So NULL also stays where the file
    has no such row yet - a file processed before the rows existed, or a
    store rebuilt stitched since its rows were written - until the file's
    next processing. What the pipeline and the copy name stands, None
    included. A file whose streams cannot be read gives its item no row
    and is not refused for it; a store that carries only part of what a
    per-stream store does is such a file, and its item's TIC is its
    polarity's, as a stale store's is. The store is asked for its keys
    and its map off its metadata (`read_peak_store_header`), here and in
    the pipeline, and is not opened for them.
  - *The rows and an item saved meanwhile.* A sync reads the file's rows
    `FOR UPDATE` and holds them until it commits (`sync_stream_rows`). An
    item that names one of them takes a share of that row when it is
    saved, so it either landed before the sync read the rows, and is
    counted among the row's readers, or waits for the sync and is refused
    by the reference once its row has gone. The create answers that
    refusal by looking the row up again and saving the item on what the
    file has by then. Without the lock the other order was open: the
    item saved between the sync's search for readers and its delete, and
    the delete refused, which fails the file's processing.

### 4.5 The composite cut: several m/z ranges, one chemistry, one spectrum

What sites want first is to acquire several scan ranges of one chemistry
in one file. The first version of this section had Mascope split such a
file into one item per range, which is how the ranges are acquired today:
as separate files, one range at a time, because the pipeline pools a
polarity. On 2026-10-05 and 06 one site ran it the other way round on an
Orbitrap Exploris 120, and what it measured changed the cut (decision 16):
the ranges are measured so that each fills the trap on its own, and they
are **stitched into one spectrum**, not kept apart.

**What the site measured.** One 25-second file per chemistry holds four
scan types, each an experiment of the method: a short reagent scan over
the whole low range at one microscan and an AGC target of 3e5, run five
times; then three analyte windows at ten microscans and 1e6, each a single
injection, run three, four and two times - a low window starting just
above the reagent ions, a mid window, and a high window recorded to
m/z 1200 and used to 900.
Against the old pair of files - one with the reagent ions in range, one
without, about 39 seconds of data between them - the one composite file
finds about twice as many peaks in one chemistry and 1.4 times as many in
the other, reaches m/z 900 where the pair stopped at 600, and samples each
chemistry twice as often; per-scan noise in the mid range fell by more
than half. The gain is in each scan, not in their number: the instrument
stores nothing below a signal-to-noise of about two, so averaging more
scans cannot lift a buried peak, while keeping the dominant reagent ions
out of a window lets its whole fill go to the analytes.

Two things the measurement settled about how such a file must be read:

- **Each scan type is a segment, read from the file.** The site's own
  conclusion is that the segments have to come from the scan trailer -
  range, microscans, AGC target, resolution - and never from the method or
  the file name, both of which were wrong on those two days. That is what
  the stream census already does (4.1): each of the four is its own
  experiment, so its own stream, with its range in the signature and its
  microscans and AGC target among the attributes. Read scan by scan on
  2026-10-06, each scan type is one scan event run several times - events
  1 to 4 of one segment, five, three, four and two scans - so the census
  of #2273 lists exactly four streams per file, and no repeat arises. The
  two chemistries' low windows differ in scan mode, one a full scan and
  the other a SIM scan; the signature records that, and the stitch does
  not care.
- **Pooling blends the scan types.** Averaged as one spectrum, every region
  is scaled by its share of the scans - five elevenths, three elevenths -
  and the gain disappears. That is what the pipeline does with such a
  file today.
- **The layout changes while the method is tuned, and the rules must not
  care** (the user's requirement, 2026-10-06). A survey of the site's
  files of 2026-10-02 to 06, by each file's own census, found 21 layouts
  under eleven method names: the four old single-range methods; a
  settle-then-measure method with two events under one filter; four
  two-segment trials of the AGC targets and the polarity order, one of
  them switching polarity between its segments; and ten four-segment
  composites that moved a window's edge, its scan mode (full scan or
  SIM), its scan count - down to a single scan - or the high window's
  top between one file and the next, all under one unchanged method
  name. So the stitch map is computed per file from that file's own
  ranges and microscans; a layout override applies only to files whose
  ranges it names, and a file whose ranges differ takes the default with
  a note in its detail; a segment may hold one scan; and nothing
  persistent is keyed on exact ranges - the signature class may churn
  with every tweak, which costs nothing while the token routes, and the
  item stays in its binding's batch for the day.

**The composite.** One polarity's segments are stitched into one
spectrum: every m/z is taken from exactly one segment, the one that owns
it under a **stitch map**, and overlaps between windows serve only as a
drift check, because two windows read the same ion up to three times
apart and a window loses signal within a couple of m/z of its edges.

- **The map, by default, is computed from the file.** A segment claims its
  range trimmed inside its edges, one per cent of the m/z at the lower edge
  and two at the upper, rounded to whole m/z - of the edge's m/z, not of
  the range's width, which is what reproduces the site's boundaries.
  Neither trim takes more than a quarter of the range's width, so a window
  that is narrow for its m/z still claims its middle half (decided
  2026-10-07, decision 17); no window the site ran is narrow enough for
  that to move an edge. Where
  two segments claim one m/z, the one with more microscans owns it; among
  equals, the window that starts higher, because a window reads weakest
  toward its top - in the overlap of the mid and the high window, the ions
  both see read 1.25 times higher in the high one in the nitrate layouts,
  file after file over a night (measured 2026-10-06 and 07). In the
  uronium layouts the same overlap holds three ions, which read 0.83 of
  the mid window in the high one; the tie-break stands on the edge, not on
  that factor, and the site drew the same boundary for both. The window
  factor is the layout's and the chemistry's: between the reagent scan and
  the low window it is 1.37 for nitrate and 2.2 to 2.5 for uronium, each
  steady to about a tenth from file to file, so the drift reading of step
  9 can report it per file and track it. An
  m/z no trimmed claim covers goes to the segment whose untrimmed range
  holds it, which is how the top of the highest window and a band between
  two windows that touch without overlapping are owned; an m/z no range
  holds is nobody's, and the composite has a gap there - the site's uronium
  layout has one, between a reagent scan that ends at 131 and a mid window
  that starts at 132. That rule gives the site's own map as it drew it:
  the reagent scan owns the bottom of the range and the band between the
  low and the mid window, which keeps the reagent dimer out of any analyte
  window, and the mid window hands over to the high one a few m/z above
  the high window's edge. Checked 2026-10-07 on the test set (11.1): each
  of the twelve composite layouts the site ran gives one map, the same for
  every file of the layout, including the layouts with a one-scan window,
  a SIM window, a high window to 1200, and two windows that touch without
  overlapping; the two maps the site drew match m/z for m/z, except that
  the drawing gave the reagent scan the two m/z above its own range. A
  layout whose settle scans and measurement scans share one range - the
  site's settle-then-measure method, two events under one filter - gives
  the measurement the whole range, and the settle stream owns nothing. The
  trim, its cap and the two tie-breaks are the whole rule (decision 17).
- **A layout may fix the map.** A shipped standard method's catalogue
  entry (5.3) carries the boundaries the method was designed with, and a
  site's own layout can set them in its recipe (section 7). The default
  is for files no entry describes.
- **In an overlap the owner's peak is the composite's, whole.** Where two
  segments both record an ion, the composite takes the owning segment's
  peak and nothing of the other's: not an average, which would be a number
  no scan measured, and not a weighted one, since the two readings are not
  on one scale (below). The other segment's peak stays in the store under
  its own stream label, masked out of the composite, and is what the drift
  reading is made of: the m/z offset between the two readings feeds the
  calibration fallback (decision 5), and their intensity ratio is reported
  per file as the layout's window factor. A step in intensity at a boundary
  is therefore expected, and left visible.
- **A disagreement far beyond the window factor is chemistry, not drift.**
  The site found that its ammonia channel, at m/z 78.07, reads twenty times
  higher in any window that holds the reagent dimer, because the dimer
  loses HNCO after the quadrupole and lands on the same m/z; and that a low
  window starting at 66 let the reagent ion itself slip past the edge and
  react in the trap, until the edge moved to 72. So one m/z can measure
  different things in different segments, and the owner rule gives the
  composite the window the method designed to measure it cleanly. Where to
  put an edge so that reagent ions stay out is what no default can know,
  and what the layout override is for. The drift reading takes a robust
  median over the shared ions and lists the ions that disagree by more
  than the factor; the profile's reagent-ion library (phase 8) can name
  the ones the instrument makes.
- **Nothing is rescaled at a boundary.** A peak's intensity is what its
  segment measured. The same ion reads differently in different windows -
  an ion taken from the one-microscan reagent scan at half of what a
  ten-microscan window would give it - so any factor that turns counts
  into a concentration belongs to the layout, and the item records which
  segment each peak came from. The reader's intensities are already per
  unit of injection time, so the averaging needs no weighting by it
  (measured 2026-10-06 on the newest file of each chemistry): in the
  overlap of the reagent scan and the low window, the ions both see read
  1.25 times (nitrate) and 2.6 times (uronium) higher in the window, where
  raw counts would read 5 and 9 times higher, the ratio of the two fills.
  What remains between windows is the layout's own factor, above.
- **A composite is a stream of streams** (3.1). It has a row in
  `acquisition_stream` (4.4) that its segments point at, its peak rows are
  its segments' rows within the m/z each owns - a per-peak mask in the
  store, beside the stream label of 4.3 - and its sum signal is its
  segments' sum signals cut at the map's boundaries.
- **One item per polarity**, pointing at the composite, named and batched
  as a file's item is today (decision 7, revised). The items of the
  earlier text - one per range, one per repeat, batched by what was
  measured - are withdrawn. The split had been built as far as the store
  before the change, and everything up to there is what the composite
  stands on. Built in #2283 (4.4): the pointer is written, and the item
  still reads the peak lists of every stream of its polarity together
  until step 6.

**As built** (#2297), for the stitch: the map, the mask, the overlap
reading and the stitched sum signal, behind `composite_scan_streams` and
written only for a file detected per stream. Read since #2307 by whatever
loads a file's peak list: a per-stream store answers its composites by
default (`load_peak_data(..., composite=True)`), so the calibration, the
matching, the peak listing and the batch exports take the composite's
rows, and the listing and the alignment average each row over the scans
of its own stream, counted on the store's own axis (`stored_scans_per_peak`;
a time range's scans by `scans_per_peak`); the sample spectrum and the
profile behind an ion's match view show the stitched sum signal of the
polarity, each stream's range averaged over its own scans
(`get_sample_sum_signal`, decided from the store's metadata: the stitched
signal where the store stitches the polarity, the pooled one otherwise; a
stale store is refused, and the spectrum route that meets one asks for its
rebuild as a match does, for whoever may rematch the sample, while the
route for several samples answers the others - #2329), so a
listed peak sits on the profile it was detected in; the store's own machinery -
the time-series fill, the refused-fill helper, the stale-store check - asks
for the whole store. What step 6 still holds is listed in section 10.

- **The rule is a module of its own,** `mascope_signal.stitch`. It reads no
  file and no store: the census in, plain values out. A stream's microscan
  count is read in one place, by the census
  (`mascope_thermo.streams.microscans`), for the map and for the guard
  below alike.
- **Two things the rule left open are settled.** An edge is read at the
  four decimals a stream's key states it to, and trimmed by exact
  arithmetic, a half going to the even m/z: an upper edge of 125 trims to
  122, a lower one of 50 to 50. On whole-number edges that is what the
  product of floats gives too, so every map checked on 2026-10-07 stands.
  And two streams the rule cannot tell apart - the same microscans on
  ranges that start at the same m/z - go by their order in the file, the
  first owning. No layout in reach needs that tie-break to be right. A file
  needs it to be the same every time.
- **A narrow window keeps its middle half** (decided in the review of
  #2297, decision 17). Each trim is the smaller of its share of the m/z and
  a quarter of the window's width. A share of an m/z is more than the
  whole of a narrow window high up: one ten m/z wide at m/z 400 would be
  trimmed by four below and eight above, claim nothing, and lose its m/z to
  whatever wider window lies over it - the wrong way round, since the
  narrow scan is the one its method aimed. Capped, it claims the m/z from
  402 up to 408, and inside a wider window of the same microscans it owns
  them, because a window that lies inside another always starts higher.
  The tie-breaks are as they were: handing an overlap to the narrower
  window outright would move the boundary the site drew between its mid
  and its high window. No map of the test set moves. Over its whole
  manifest, 2,568 files and 1,852 stitched polarities, every map is the one
  of the check of 2026-10-07, and no window is capped: the one nearest, a
  SIM window from 72 to 110, has a quarter of its width at 4.3 times its
  larger trim.
- **A run owns its lower edge and not its upper:** `lower <= m/z < upper`,
  in whole m/z, for a peak and for a sample of the signal alike. A stream
  of several ranges, a multiplexed scan, claims each of them. A stream
  whose filter states no range cannot be placed: it owns nothing, and the
  map says so in its notes.
- **The boundaries are the instrument's m/z.** A calibration moves a
  file's peaks and signals by parts per million and leaves its method's
  ranges where they were, so a peak or a sample is placed by the factor
  its file carries. The boundaries are multiplied by the factor, which
  places a value exactly as the m/z the instrument recorded would be
  placed; taking the factor off the values does not, since a product
  divided back is not always the number it was (of the 860 whole m/z from
  40 to 900, five come back a float low from a factor of 0.999995). A
  file's mask is then the same whether its peaks are detected before its
  calibration or after.
- **What the store carries.** `composite` along `mz`: true where the
  peak's own stream owns its m/z, and on every peak of a polarity with one
  stream, so the mask of any per-stream store reads one way. The attribute
  `stitch_map`: the rule's version, per stitched polarity the runs
  `[lower, upper, stream index]` and whether the rule or a layout drew
  them, and what was left out of the map, in words. The attribute
  `stitch_overlaps`, below. A peak the composite leaves out keeps its row,
  its label and its intensity. A per-stream store that carries no map is
  refused as stale, since the rebuild that answers a stale store draws one.
- **The overlap reading,** one for every pair of streams of a polarity
  whose claims meet, over the m/z both claim. It takes the peaks a load
  keeps, pairs two where each is the other's nearest within 5 ppm, and
  compares their heights per scan, the second stream against the one whose
  range starts lower. It records the m/z both claim, how many ions they
  share, the quartiles of the ratio and of the m/z offset, and the ions
  more than three times off the median ratio - as far apart as two windows
  of one layout have been seen to read an ion - the twenty furthest listed
  and all of them counted. A pair whose claims meet over an m/z or two and
  share no ion is recorded as that, which is what a calibration looking
  for a way across has to know.
- **Read back on real files** (2026-10-07, on the code as it stands after
  the review): two files of each of the test set's 21 layouts, or the one
  file a layout has, 40 files; and the 187 Orbitrap files of the
  regression corpus.
  - Each of the 29 test-set files that run more than one experiment in a
    polarity gets the map of the check of 2026-10-07 from its store, with
    nothing configured, the settle-then-measure ones giving the
    measurement the whole range. The other 11 hold one stream per
    polarity, the polarity-switching trial among them, and are detected
    whole.
  - The shared ions and the offsets are those of the census taken from
    the scans (above). In the nitrate layouts the reagent scan and the low
    window share 15 to 28 ions, 0.3 to 0.6 ppm apart, and the mid and the
    high window 30 to 67, 0.3 to 0.6 ppm apart; in the uronium ones the
    reagent scan and the low window share 10 to 36, and the mid and the
    high window 3 to 5.
  - **The ratio runs above the census's, and moves more from file to
    file.** Between the nitrate reagent scan and the low window its median
    is 1.3 to 2.2 over nine files, where the census found 1.37, steady to
    a tenth. A peak's height is summed over every scan of its stream, one
    that missed the ion included, and the census averaged an ion over the
    scans that held it. Measured on ten of the files: the one-microscan
    reagent scan misses a shared ion in 4 to 15 per cent of its scans, 40
    in one file, and the ten-microscan windows in next to none; counted
    over the scans that hold each ion, the same ions give 1.19 to 1.46 in
    the nitrate files. So the factor as recorded is the layout's times
    what the reagent scan missed. The drift reading of step 9 has to allow
    for that, or be taken over the scans that hold each ion, which needs
    the peaks' timeseries and not their list.
  - **The ion the site found by hand is the one listed.** In all eleven
    uronium files whose low window leaves the reagent dimer out - five
    layouts - the reading of the reagent scan against the low window lists
    one ion, m/z 78.065, at 0.06 to 0.14 of what the reagent scan reads of
    it, where the ions around it read two to three times higher in the
    window. In the two files whose low window reaches the dimer it is not
    listed.
  - No ion is taken twice, or by neither stream: in none of the 32
    per-stream stores does an ion two streams record have its two
    readings on the two sides of a boundary.
  - Every other store is what it was. The corpus's 182 detectable files
    give the same pooled store as before, array for array, and with the
    setting on, 179 of them are detected whole and carry nothing of the
    stitch. The three detected per stream are its two composite files and
    the hour-long polarity-switching file (below).
- **The stitched sum signal** is read by `get_composite_sum_signal`: each
  stream's own cached sum signal within the runs it owns, on one axis,
  every sample labelled with its stream as `segment`. Averaged, each
  sample is divided by the scans of its own stream, since the streams of a
  composite hold different numbers of them. A time range takes each
  stream's scans inside it, and a stream with none is left out, its m/z a
  gap of that range's signal. The reader is asked for every stream before
  anything cached is served, so a key the file no longer holds is a stale
  store here as in a fill (4.3). The signal is cached beside the streams'
  under a name that carries its runs and the keys they index, and is a
  sum signal of its file by name, so whatever moves or removes a file's
  cached sum signals takes it along: applying a calibration rescales it
  with them.
- **The layout hook.** `stitch_map` takes a layout: per polarity, runs
  that name their owner by its scan range, since a stream has no other
  name that holds from file to file. It applies to a file that holds the
  ranges it names, each measured by exactly one stream, and is passed over
  with a note where it does not, the polarity taking the default map.
  Nothing hands one in yet. Step 9 reads it from the catalogue entry and
  the recipe, and has to decide what a rebuild of a store goes by where a
  layout fixed its map: a rebuild is handed no layout today, as it is
  handed no decision.
- **What the steps after this one meet.**
  - **A repeated experiment is one segment only where it is the whole
    polarity.** Streams the stitch cannot rank - the same scan ranges at
    the same microscans - are to be one segment of their composite,
    averaged together (decision 14). Detection gives each stream its own
    peak list and the stitch takes each on its own, so such streams tie,
    the first owns, and the others are left out whole.
    - *The guard, as built* (decided in the review of #2297, widened in
      MAS-208 as MAS-249 decided on 2026-10-22).
      `mascope_thermo.streams.peak_streams` counts what a polarity's MS1
      streams measured, and not the streams: their scan ranges and their
      microscan count, which are all the map is drawn from. Two streams
      that agree on both tie on every m/z they claim, and only file order
      would choose between them. A file is detected per stream only where
      some polarity measured more than one thing. A polarity of nothing
      but such streams is one thing measured, and its file is detected
      whole, on the path it takes with the setting off: pooled, its
      streams averaged together. The resolution, the scan mode and the
      AGC target do not set such streams apart, and neither does their
      order in time: every stitched file in reach runs each window's scans
      as one contiguous block, so "interleaves" cannot tell a composite
      from a repeat. The widening only ever moves a file from per-stream
      detection to whole, so no stitched file of another shape moves, and
      neither do the single-stream goldens. A file stitched before it is
      detected whole by its next re-processing: the detector asks
      `peak_streams` on every detection and detects whole where it answers
      nothing, whatever the file's `.props` records.
    - *What it pools.* Of the corpus's two polarity-switching files, the
      one that runs one scan twice in each polarity, as before. And the
      targeted MS2 file of #2422, which runs its survey scan at R=60000 for
      37 scans and then at R=120000 for 90, on one range at ten microscans
      and the same AGC target, and records no scan event. Stitched, its
      map was `{'-': [[40, 600, 0]]}`: the sample was matched on the first
      37 scans, all taken before its first MS2 scan, and none of the second
      stream's 4,102 peaks reached the composite. Detected whole, its
      polarity averages 126 of its 127 scans: all but the first, whose
      TIC reads as an outlier, and the reader leaves such a first scan out
      of any file. That mixes the two resolutions' profiles into one peak
      list and one instrument fit, which is what every such file got
      before the cut: no worse, and not right. The census keeps each
      stream and its span in time, and cutting such a polarity at its
      streams' boundaries is phase 6's, by the `blocks` and `gaps` rules
      of 6.1 (section 10).
    - *Counted by scan range alone, the guard would undo step 3 for the
      settle-then-measure method.* Its two events share a filter and a
      range and differ in both settings, one microscan at 3e5 and then ten
      at 1e6, so by range they are one experiment run twice and would be
      pooled again. Their microscans keep them two, and the measurement
      owns the range. Read with the reader as it is now, each of the three
      such files sampled from the test set is detected whole that way and
      per stream as built, and the test set's manifest counts 149 files of
      the layout.
    - *What remains: a repeat beside another experiment.* The hour-long
      corpus file runs a wide scan and then the same narrower scan three
      times, in each polarity. Its polarities measured two things, so it is
      detected per stream, and the three runs still tie: each of its
      composites takes about 2,100 peaks from the first run and none of
      the 4,300 to 4,500 the other two hold, where pooled the three are
      averaged together. The same holds for a group of one range in a
      polarity of a file detected per stream for its other polarity's
      sake: a file is detected whole or per stream, not a polarity. Making
      them one segment needs the reader to select several streams as one,
      which it does not do. It is on #2098 under decision 14, and it is
      what is left of this item among the things the setting waits for
      (MAS-249, iii). Until then the processing detail names such streams
      apart: by scan range, then by resolution where two of a polarity run
      one range and mode at two, then by scan event where the key names
      one (`m/z 40-600, R=60000`).
  - **An ion on a boundary can be read twice or not at all.** The two
    streams of an overlap read one ion up to a ppm apart, so an ion within
    that of a boundary can have each reading on its own stream's side, or
    each on the other's. Boundaries are whole m/z, where few ions are, and
    no file read so far holds one.
  - **A calibration per segment** gives each run of a stitched signal its
    owner's factor (#2332). Two runs calibrated apart need not meet at one
    m/z: a boundary shows a gap or an overlap of the difference of the two
    factors, and where the earlier run's last samples lie above the later
    one's first, the later run starts above them, so that the axis only
    rises. The spectrum route places each run by the segment its samples
    carry, and answers each run's own edges. The chart draws an edge two
    runs share as one boundary, at the lower run's, and both runs up to
    it: two facing edges within 50 ppm are one, where a stretch no run
    owns is a whole m/z or more (`segments.js`, `runsAsDrawn`).

**What stays from the first version, and why.**

- **Only files that measure more than one thing in a polarity are
  touched.** A single-stream file takes the path it takes today, byte for
  byte, which the demo goldens pin, and so does a file whose polarities
  only run one range at one microscan count, an experiment run again or a
  resolution changed part way through (the guard above).
- **Per-stream peak detection, time axis and TIC** (4.3). A segment's
  peaks are found on its own averaged scans, against its own noise, which
  is where the gain is; a peak's timeseries runs over its segment's scans.
- **One instrument function per segment** (4.3), fitted on the segment's
  own summed signal; a window too thin to fit borrows its sibling's.
- **Calibration per segment** (phase 4). Not optional: the site measured
  offsets of about a ppm between its segments, and three to four ppm below
  m/z 50 from the instrument itself - the shared ions of the reagent scan
  and the low window sit 0.7 ppm (nitrate) and 0.1 ppm (uronium) apart,
  those of the mid and the high window 0.4 ppm, medians measured
  2026-10-06; and the Orbitrap apply rescales every
  peak row of the file, so the segments' rows must be rescaled each by its
  own fit, which the stream label makes possible.
  - **One binding, one calibrant collection**, counted per segment, on the
    anchors inside its range. The analyte windows exclude the reagent ions
    by design, so their anchors are analyte ions the collection has to
    carry.
  - **Each segment is calibrated on its own anchors whenever it holds
    enough** (decided 2026-10-06: a ppm is a large error, so what follows
    are fallbacks, and the quality block names which one a segment got).
    That asks something of the collections: the profile's calibrant
    collection (phase 8) carries anchors that reach every window of the
    standard layouts - reagent ions where the range holds them, known
    analyte ions elsewhere - and a site's own collection is checked
    against its layout, the processing detail naming a window no anchor
    of the collection falls in.
  - **A segment still short of anchors borrows the fit of the nearest
    segment in m/z** of its polarity, and its quality block says so
    (decision 5, revised 2026-10-06). The earlier rule had it fail and
    borrow nothing,
    on the argument that two ranges trap different ion populations; the
    measurement bears the argument out and bounds its cost at about a ppm,
    where an uncalibrated segment's error is unbounded.
  - **The overlaps carry the calibration across** (proposed 2026-10-06, on
    the user's point that not every segment holds a known anchor), as the
    first of the fallbacks. The Orbitrap calibration is one factor per
    segment. A segment that holds anchors is fitted on them, as today. A
    neighbouring segment short of anchors takes that factor shifted by
    the median m/z offset of the ions both segments measure in their
    overlap, chained segment to segment; a segment with no usable overlap
    takes its neighbour's factor unshifted, and the quality block says
    which of the three it got. It needs no anchor outside the reagent scan
    and no configuration; what it needs is enough shared ions above the
    noise in each overlap, which the layout decides. Measured 2026-10-07 on
    264 files of the test set, every composite layout sampled and the two
    settled ones over a night (ions seen in at least half of a segment's
    scans, matched within 5 ppm, inside the trimmed overlap): in the
    nitrate layouts the reagent scan and the low window share 25 ions and
    the mid and the high window 29, file after file; in the uronium ones
    the reagent scan and the low window share 11, and the mid and the high
    window only 3. The reagent scan reaches the mid window over two m/z
    and shares nothing with it in either chemistry, and the low and the
    mid window do not overlap at all. So in both of the site's layouts the
    chain from the reagent scan breaks at the mid window - the window that
    holds most of the analytes - which therefore needs anchors of its own
    (the collection requirement above) or borrows unshifted. The offsets
    the overlaps do measure are small and stable: nitrate's two read -0.44
    ppm, within a quarter of a ppm from file to file over the night;
    uronium's reagent-to-low -0.2, and its three-ion mid-to-high +0.8. The
    shipped standard methods should overlap neighbouring windows by a few
    m/z, the low and the mid window included, for this reason.
  - **As built** (#2332; `OrbiCalibrationHandler._fit_per_stream`,
    `mascope_signal.mz_factor.carry_across`). The fit of a sample of a
    per-stream store is one fit per stream of the sample's polarity, each
    made as a file's is - the same matching, the same filters, the same
    selection among calibrants that disagree - among that stream's own
    peaks. The polarity's streams are the store's by what their keys say,
    one that reads nothing above the noise included: left out it would be
    given no factor to take from a neighbour. All of a stream's peaks: a
    stream is calibrated on what it read, so a
    calibrant it holds calibrates it whether or not the composite takes
    that reading from another stream. "Enough" is what a file needs, one
    calibrant for an Orbitrap, and each fitted stream is judged by the
    file's quality bar on its own block, so a stream anchored to a wrong
    peak is an issue of the file that names the stream. With one stream
    fitted, the file's block is over that stream's calibrants alone, so an
    issue of both is reported once, as the stream's. A stream fitted on
    too few calibrants to vouch for its own correction - one point, or
    isotopes of one ion - is vouched for by another stream of the file
    that can (calibrants of several ions, clearing the bar on its own)
    when their corrections lie within `STREAM_CORROBORATION_PPM`, 2 ppm:
    both then read the instrument's offset. Without it, an instrument
    22 ppm off turned every such file from the drift badge to the
    warning badge, though its one-calibrant ranges read 0.1 to 0.8 ppm
    from the others. A stream that yields no fit takes a factor from one
    that has:
    - across an overlap that shares at least five ions
      (`OVERLAP_SHIFT_MIN_SHARED`; the median of fewer is too much one
      pair's), everything the fitted streams reach by one overlap first,
      then what those reach, the overlap sharing more before the one
      sharing fewer. The offset is the one the store recorded when the
      peaks were detected, of the two streams as the instrument read them;
    - else unshifted, the stream nearest in m/z to one that has a factor
      taking it as it is - nearest by their scan ranges, the gap between
      two and then the distance of their middles - and the overlaps are
      then tried again from
      there, so that two windows that share ions keep their measured
      distance though neither holds a calibrant.

    With no stream fitted there is no fit, as for a file that holds no
    calibrant, and the fit answers the reason a stream gave where one held
    calibrants and had them turned down, as a file fitted as one does. A
    calibrant's share of the ion current (`calibrant_to_tic`) is of its own
    stream's scans, which its intensity is averaged over, so a narrow
    window is not measured by scans that are mostly other streams'; the
    file's is each fitted stream's share weighed by that stream's ion
    current. The fit's quality block lists the polarity's streams under
    `segments`: for each its factor, whether it came from `anchors`, an
    `overlap` or was `borrowed`, from which stream, the shift and the ions
    shared, and for a fitted stream its own quality block. The calibrants
    kept are listed together, each naming its segment. Under the site's
    settled layouts that gives the uronium mid-to-high overlap, at three
    shared ions, no shift: the high window borrows unless the collection
    reaches it.
- **The first-scan rule within the segment.** The reader leaves a file's
  first scan out when its TIC is five times the median of the others. In a
  composite file the first scan is a reagent scan with the reagent ions in
  range, and most of the others are analyte windows without them, so the
  file-wide comparison drops a valid scan from every file of one of the
  site's two chemistries, and its item starts at the second scan. Since
  #2278 the comparison is with the other scans of the first scan's own
  stream (4.3), which is what the site asks for. Checked on the newest
  file of each chemistry (2026-10-06): the uronium file's first scan is
  5.8 times the median of the file's other scans and 0.98 times the
  median of its own event's, so the file-wide rule drops it and the
  per-stream rule keeps it; the nitrate file's is 2.2 times, kept by both.
- **The reagent-segment normalisation** the site wants - each analyte's
  counts over the reagent ions of the same file - becomes possible once
  the reagent ions are in every file again, and is a consumer of the
  profile's reagent ions (phase 8), not of the stitch.
- **Left for later:** MS2 attachment, polarity-switching files (each
  polarity already gets its own item), items per segment for a site that
  wants them (phase 7), and the rebuild of files already ingested, which
  rule 1 of 9.1 replaces with an explicit re-process - the site's
  composite batches among them.

Scale: at 25 seconds a file and the two chemistries in turn, an instrument
writes some two thousand files a day, each with four segments and one
composite, so the stream table takes about ten thousand rows a day from
it.

An Orbitrap feature by construction: a TofDaq file is one acquisition on
one mass axis and has nothing to stitch. The standard methods of 5.3 are
where composite layouts will come from, and a catalogue entry carries the
expected signature class and the map, so a site configures nothing.

---

## 5. Chemistry binding

### 5.1 What a binding points at: the chemistry profile

A binding points at a **chemistry profile**. In storage a profile is an
**ionization mode** row, because every downstream consumer reads one -
mechanisms, calibrant collection, diagnostic collection and, for assignment,
the resolved profile - and a profile is the seeded, system-owned kind of that
row: a fixed identity (`system_key`) that reads the same on every server, a
name, a polarity, its mechanisms and its collections. A site's own modes are
the same row without a `system_key`, and stay bindable. They are the advanced
path, not a second mechanism.

What a regular user needs from a profile, and how far each part is built
(2026-09-30):

| A profile carries | State |
|---|---|
| Its identity, name, polarity and adduct panel (mechanisms) | shipped in #2193: eleven chemistries seeded at every start (`mascope_backend.ionization_catalogue`, `db.admin.ionization.ensure_system_modes`) |
| Its calibrant collection: the reagent-ion library as m/z anchors | built (MAS-312): seeded at every start for the seven chemistries with a reagent, the reagent ion and its own clusters; a site's own collection on the mode still wins |
| Its diagnostic collection: the reagent ions to look for | built (MAS-312): every line of the reagent, seeded beside the calibrants |
| Its place in the browser | not built; the listing hides an unadopted profile unless asked (`include_system`), and the frontend never asks, so Choose chemistry cannot offer one |
| Recognition: a fingerprint, and a hint on the method name | phase 5, and a measurement in phase 8 |

The first row is what made the method binding measurable at all: judged on the mode
record, a third of the fleet's Orbitrap files look ambiguous; judged on the
chemistry a profile names, three in a hundred (2.4). The next three rows are
phase 8, which is what makes a profile usable on the day a server is
installed. Until the browser lists the profiles, a fresh server processes its
first file only after someone has built a mode the advanced way.

The versioned `reagent_profile` row of `chemistry_profiles.md` (section 3.1
there) is the same object with an element grid and a matrix context beside
it. The seeded mode's `system_key` is the identity that migrates into it; a
binding then points at the profile row, and nothing in the ladder changes.

### 5.2 The ladder

Rungs are tried per stream, strongest first. The first rung that yields
exactly one mode binds.

| Rung | Source | Writes | Teaches the method binding? |
|---|---|---|---|
| 0. Declared | The acquisition's own record: a control-program journal, an agent-uploaded sidecar, a mapped analog input (phase 7) | `declared`, confirmed | yes |
| 1. Explicit | A person: manual processing, re-routing, a review decision | `explicit`, confirmed | yes |
| 2. Method binding, confirmed | `method_binding` on (instrument, method identity, signature class), once a person has confirmed it | `method`, confirmed | - |
| 3. Filename token | Today's rule, evaluated per stream polarity and requiring one mode per polarity; the advanced path's override | `token`, learned | yes |
| 4. Method binding, learned | The same row while it is only learned: unanimous on one chemistry, keyed on a real method name, its row applicable to the instrument. With no row for the instrument yet, a shipped standard method the file's method matches supplies one (5.3) | `method`, learned; `catalogue` on first contact | - |
| 5. Detected | Section 5.4, only when its guards pass | `detected`, **provisional** | only after review |
| none | - | stream parked as `needs_chemistry` | - |

**Why a learned binding sits below the token, and a confirmed one above.**
The order was first decided the other way round (decision 2), on the strength
of the method key. The first fleet measurement (5.7) showed where each order
would act: every file the binding could gain is a file no token binds, and every
file where the two could disagree is one a token already routes. Above the
token, a learned binding could only re-route what routes today; below it, it
routes what parks today and changes nothing else. A person's confirmation is
a different kind of evidence - it says what the method is, whatever a file
was named - so a confirmed binding outranks the token, as an explicit choice
does. Confirmation does not exist yet. The report of section 10 is the half
of it that reads: for every key it says what confirming would change, which
is why it asks the rung about the files a token already names. The flow that
records a confirmation, with the column naming who made it, follows.

**A person's choice, as built, stands ahead of the declaration as well as
the token, and stays.** The table ranks a declaration above an explicit
choice, which is the order of the evidence where both are new. They are not
new together. A record is stored as it was sent and cannot be corrected, so a
choice made after it is the one correction there is, and it is not checked
against the record when it is made. Until bindings per file have a table of
their own, the choice lives on the file's items (`bound_by = "explicit"`),
and re-processing keeps it ahead of the record and of a token in the file's
name alike, until a person chooses again (5.6). There is no action that
returns a file to automatic binding: choosing the mode its record or its
name would bind it to is how that is done.

**Rung 4 holds the learned binding. The instrument default once planned
there was dropped, and #1463 is not one.** The default was to be admin-set
per (instrument, polarity): what an instrument runs, for a file nothing else
identifies. Measured on the production fleet
before building it, that is a fiction. On the largest server 13 of its 16
instruments have run more than one chemistry - the busiest has run 55 - and 78
of its 116 modes carry a token. An instrument does not have *a* chemistry; it
switches between them, and a default would bind a file to whichever one was set
last. A default fires precisely when no other evidence exists, so a stale one
would route files wrongly with nobody looking, and it was to be written
`confirmed`, which is not reviewed.

What #1463 asked for instead, and what it became, is a **filter**: an
ionization mode may belong to one instrument, so the same filename token can
mean a different chemistry on each, and a mode only ever run on one instrument
stops competing for every other instrument's names. That is rung 3 getting
sharper rather than a rung below it. It also opens the way to per-instrument
configuration beyond chemistry (the `Instrument` row of the target model in phase 8).

A site that genuinely runs one chemistry per instrument is served by rung 4
once its method has been seen once, which is the same outcome without a
standing setting to go stale.

**Detection runs on every MS1 polarity, whatever rung bound it** (built as an
audit, 5.4). It stores its evidence on the file, per polarity, beside the
rung and the mode. A disagreement with the binding is logged now; once the
rung binds, a strong one raises a review item. Examples: "bound to bromide
by method, no Br- or Br2- found"; "a nitrate method, but the 15N/14N anchor
ratio says labelled".

### 5.3 Method bindings

`method_binding` maps (instrument, method key, signature class) to a mode,
and records:

- `state`: learned, confirmed or provisional;
- `source`;
- `first_seen`, `last_seen`, `n_streams`, `n_disagreements`;
- who confirmed it.

**Scoped to the instrument.** A mode that belongs to one instrument is matched
against that instrument's file names alone. Where a scoped and an unscoped mode
match one polarity and the instrument's own token covers the shared one - the
same token, or a longer one - the instrument's own wins; a name carrying two
different tokens stays ambiguous and parks, as it did before. A shared token
*more* specific than an instrument's own is refused when it is configured: in one
polarity nothing could resolve it, since it would match the same files and the
instrument could not add its own longer token either. Overlapping tokens are
refused whatever their polarities, as they were before a mode could be scoped,
so a pair that two polarities would have separated is refused with the rest.

A token is therefore unique among the modes that could match one file rather
than unique outright: at most one unscoped mode per token, and at most one per
(token, instrument).

**The method key** is the normalised method file name: the basename, case
folded. For Orbitrap this is `sample_info["inst_method"]` (read again since
#2155); for
Tofwerk, the `Configuration File` attribute. A content hash replaces it once
method text can be extracted reliably (the retired `ionization_method_config.md` 6.1, in
git history).

**The signature class** is polarity, analyzer, source, scan mode and scan
ranges, without precursors. A polarity-switching method can therefore bind
two chemistries, one per polarity. It is built from the signatures of a
polarity's MS1 streams, each counted once, and not from their keys: a key
names an experiment only where another of the same file shares its
signature (4.1), so a class built from keys would change with how far a run
got, and one method would be keyed two ways. A method that repeats an
experiment, or runs one scan definition at two microscan counts, has the
class it had before streams followed the experiment.

**Learning:**

- A stream bound by rungs 0, 1 or 3 creates or refreshes its key's binding.
- A binding learned from a token routes later files of the same method
  without the token. Sites wean themselves off tokens without doing
  anything.
- A detected binding becomes a method binding only after someone confirms
  it.
- **A key routes only while its history agrees on one chemistry.** Learning
  records the set of chemistries a key has been seen with; the binding routes
  only while that set holds exactly one. A key seen with a second chemistry is
  marked `ambiguous` and the binding is skipped for it from then on, so the token
  decides as it did before. This is not the same as the disagreement counting
  below, which acts on a binding that already exists: a key that was never
  unanimous must not become a routing binding in the first place. On the fleet
  as measured in 2.4 this holds back 18 of 408 Orbitrap keys.

**A binding follows what its method runs now.** Unanimity is judged on the
chemistry, so two mode rows for one chemistry - a site's old row and the one
that replaced it, or its own row and the profile it adopted - never make a
key ambiguous, and the row the binding points at is what its files bind to,
batch name and collections included. As first built the row was the first
one seen and never moved (5.7). The binding now also records the row of its
newest observation and re-points to it once the last three observations
agree on it; a single re-bound file does not move it. The backfill folds the
whole history the same way, oldest first, so the row it leaves is the newest.

Built in #2255: `candidate_mode_id` and `n_candidate_streams` on the binding,
and `bindings.follow_row` as the one rule both the learner and the backfill
apply. Any observation agreeing with the row clears the run, so the
threshold counts the last three and not three spread over a year; an
ambiguous key is left alone, since it routes nothing. The backfill's merge
into a row live learning already made takes the history's row when the file
that row last learned from still has items the backfill reads - so the
history held everything the row knew, and more. Not a comparison of
`last_seen`: the row's is the wall clock when a file was processed and the
history's is a file's acquisition time, and a file is always processed after
it is acquired, so comparing them would drop the history for exactly the
rows the re-run exists to move. This is what makes the re-run move the rows
every server has learned in shadow, and what makes a second run free. A
count of files naming another row is deliberately not a disagreement:
`n_disagreements` stays a count of chemistries, so a report of unreliable
keys does not list every site that has renamed a mode. The report of section
10 shows those separately, as a token naming another row of the same
chemistry - the shape nearly every disagreement on the fleet turned out to
have (5.7).

**One path the threshold does not cover.** Observations reach a binding in
the order files are *processed*, while the fold reads them in the order they
were *acquired*, and re-processing a batch of old files is routine. A mode
kept from a file's own items teaches nothing (#2254), which covers most of
it, but a re-processed old file whose filename token still resolves to the
retired row binds on the token and teaches at full strength - so three of
those in a row walk the binding back to the retired row. (Not a file a
person chose the chemistry of: its choice is kept whatever its name says,
and a kept mode teaches nothing - 5.6.) Whether that can
happen at a site depends on whether its old token still names the old mode:
a token is unique among the modes that could match one file, so the two rows
carry different tokens or the retired one carries none at all. It is left
uncovered deliberately. By the cost argument above it is the cheap
direction - the row is the same chemistry and sits below the token, so a
token-bearing file is unaffected and a token-less one lands on a row of the
right chemistry - and the next three files of the method move it forward
again. Closing it properly needs the newest acquisition time on the binding,
so that an observation older than what the row has already seen is ignored;
that column is worth adding when something measures that this is happening.
`report_method_binding_disagreements` is what would show it: a key whose
token names the row the site moved away from, on files acquired long before
the ones it has just read.

**Why three.** The two ways to be wrong cost different amounts, so the
threshold sits on the cheap side. Moving too eagerly is the expensive error:
one corrected file would drag a whole method's routing with it. Moving too
slowly is nearly free, because this rung is below the token - a file with a
token is unaffected either way, and a file without one routes to another row
of the same chemistry, which is where it would have parked before the rung
existed. Three is the smallest count that no single re-bind, and no pair of
them on one afternoon, can reach. It is also fast in practice: a method in
daily use makes three observations within a day, while a method used twice a
year is held back for a season, which is the right way round. Set it as a
named constant and move it on evidence:
`report_method_binding_disagreements` lists the keys following a move that
has not landed, with how far each run has got, which is what would show a
real change waiting too long.

**The standard-method catalogue.** Mascope ships, beside the profiles, a
method file per chemistry and instrument type for the operator to load on the
instrument, and a catalogue entry for each: the method's file name, a hash of
its text, the profile it runs (`system_key`), its polarity and its expected
signature class. Drafts of the methods exist and are the input to the
entries. A file whose method matches an entry, on an instrument that has no
binding for that key yet, binds to the entry's profile and writes the
instrument's binding with source `catalogue`, so live learning carries on
from there and a site on a shipped method never sees a parked file. Three
rules for the entries:

- **Content first, name second.** The reader can extract the method text, so
  a shipped file's hash is known when the entry is made, a renamed copy still
  matches, and an edited copy does not; the name is the fallback for readers
  that give no text (the retired `ionization_method_config.md` 6.1). An edited copy that
  keeps the name parks once, like any unknown method, and its click teaches
  the instrument's own binding.
- **A mismatched signature class is noted, not refused.** A site that keeps
  the method's name and chemistry but changes its ranges still gets the
  profile; the processing detail says the scans differ from the shipped
  method.
- **Shipped TOF configurations carry a distinct name per chemistry.** The
  constant name is what makes the method key worthless on TOF today, and a
  shipped configuration named for its chemistry removes that for every site
  that adopts it.

The catalogue is consulted in rung 4, below the token: a site's own token
still wins, as it does over any learned binding.

**A method name that is a constant is no method name.** Some instruments
report a fixed configuration name for every acquisition - Tofwerk's
`currentacquisition.ini` is one, and it covers 82% of the fleet's TOF files
across several chemistries. Such a name identifies nothing, so it is treated
as a missing method name and falls through to the signature-class key below,
which yields to the token. Unanimity does not cover this on its own: an
instrument that has run one chemistry so far looks unanimous, learns a
binding from a constant, and then outranks the token when the reagent
changes.

**Conflicts.** A file whose key is bound but whose higher rung or audit says
otherwise:

- never overwrites the binding;
- is processed on the stronger rung;
- raises a review item;
- increments `n_disagreements`.

A key that keeps disagreeing is shown as unreliable. One method used with
several reagent bottles is the expected cause.

**Backfill.** Every existing ACQUISITION item provides (instrument,
`method_file`, polarity, mode):

- Files ingested up to June 2026 carry their method name.
- Later files carry it once `populate_orbitrap_method_file` (#2155) has run
  on the server, which it has: measured in September 2026, every production
  server had a method name on all but a handful of its Orbitrap files.
- A file of a census-bearing instrument also needs its scan-stream census,
  because the signature class comes from the census and nothing may be
  substituted for it. The census is recorded when a file is converted, and
  never afterwards, so a file converted before it shipped carries none and is
  skipped. `backfill_scan_stream_census` reopens those files and records one
  from the raw data kept beside each converted sample. Measured on the
  production fleet in September 2026 that was every Orbitrap file a server
  held, so the census backfill runs first or the method backfill learns
  nothing on the side where the method key discriminates at all.

A server that installs phase 2 and runs both backfills therefore starts with
bindings for every method it has already routed.

**Without a method name** (some older instruments, generic TOF
configurations), the key falls back to the signature class alone. Such a
binding stays learned, is never confirmed automatically, and yields to a
token.

### 5.4 Detection

**Built as an audit** (MAS-92, #2649, 2026-10-26). Each MS1 polarity of a file the
pipeline binds or parks is read for its reagent ions
(`mascope_tools.composition.chemistry_detection`), and what the detector
calls is stored on the file beside what bound the polarity
(`process/detection.py`). It binds nothing. What follows is the design as
built, then what it measured on the corpus, then what it takes to bind.

**The fingerprint** is each shipped profile's own ions. They are read off
the reagent libraries of the assignment plan's step 3.3
(`mascope_tools.composition.reagents.REAGENT_CLUSTERS`), their reagent and
calibrant families, so the fingerprint, the calibration anchors and the
adduct panel stay one table.

| Profile | Anchors | The rest of the fingerprint |
|---|---|---|
| bromide | Br-, Br2- | its hydrates, Br3-, HBr.Br-, BrO-, BrO3- |
| iodide | I-, I2- | its hydrate, I3- |
| nitrate | NO3-, HNO3.NO3- | (HNO3)2.NO3-, the hydrates |
| 15N-nitrate | the same, labelled | the same, labelled |
| uronium | urea.H+, (urea)2.H+ | (urea)3.H+ |
| fluoranthene beam, + and - (Orbitrap only) | C16H10+, C16H10- | the cation's satellites and fragments, two PAH ions it carries |

- **The air's ions are left out.** Every negative library carries the air's
  nitrate and carbonate, and every positive one protonated water, NO+ and
  O2+: they say a discharge was there, not which reagent it ran.
- **An ion's isotope lines count with it.** Bromide's 81Br line is half of
  its monomer's signal.
- **A chemistry without a reagent ion has no fingerprint**: protonation,
  deprotonation, ammonium, an ambient-ion mode. It is never called, and no
  call is its spectrum's correct answer.

**Input.**

- The polarity's peak list, as its sample reads it. A stitched polarity
  reads its composite, each peak averaged over its own segment's scans, so a
  reagent window and the analyte windows of one method are one spectrum.
  Heights on an Orbitrap, areas on a TOF; the axis as acquired, before the
  file's m/z calibration is applied.
- The polarity's scan ranges: its MS1 streams' in the census, else the
  file's own m/z range.
- Windows per instrument class. The anchors are found within 50 ppm on an
  Orbitrap and 300 ppm on a TOF, and say where the spectrum puts the
  reagent's masses; every other ion is claimed within 5 or 20 ppm of the
  mass they correct (`match_reagent_clusters`). Wide because the axis is
  read as acquired: a file nothing binds has no calibration, which needs a
  chemistry. The corpus holds Orbitrap files up to 31 ppm out before
  calibration and TOF files up to 160 ppm out. A TOF's peaks are about
  200 ppm wide, and version 1 kept its window to that one peak. Production
  showed TOF axes further out (MAS-640, below): one TOF read +181 to
  +245 ppm out and called almost nothing, and the largest fitted
  axis error on three TOF sites was 282 ppm. So the TOF window is 300 ppm
  since version 2. The claim window is unchanged: the other ions still
  have to sit within 20 ppm, plus half the anchors' spread, of the
  anchors' own offset (`calibrate_on_anchors`). Since version 4 (MAS-1244,
  #2968) that spread adds at most the claim window itself, so the
  tolerance is at most twice it: 40 ppm on a TOF, 10 ppm on an Orbitrap.
  Unbounded, a TOF profile whose anchors disagreed across the 300 ppm
  anchor window read a tolerance of 296 ppm (MAS-707, four production
  sites). The cap changed no call there, over about 17,000 polarities read
  again: called profiles disagree by at most 66 ppm on a TOF and 7.3 ppm
  on an Orbitrap, a spread of 33 and 3.7. A stored answer of versions 1
  to 3 reads as one of version 4. The reagent pass of the assignment
  engine calls the same function at its own windows and keeps the spread
  whole.

**The decision**, in order (rules version 5; versions 3 and 4 had step 5 for
nitrate alone, version 2 had no step 5,
and version 1 also kept the anchor window of a TOF and of an unknown class
to 200 ppm):

1. **Coverage, the no-call rule.** A fingerprint none of whose anchors is
   inside the scan ranges is *unobservable*, not absent. Only observable
   fingerprints compete. With none observable the answer is `unobservable`.
2. **Size.** A spectrum of fewer than 30 peaks is not read (`none`): an
   ambient acquisition at its noise floor holds two or three, and whatever
   claims one of them explains it all.
3. **Label ratio.** Where 15N- and 14N-nitrate are both observable, the
   labelled anchors' intensity is divided by the unlabelled ones', over the
   anchor pairs whose two masses were both recorded. At 5 or more the
   labelled profile stays and the other leaves the field; at 0.1 or less
   the unlabelled one does - natural abundance puts nitrate's 15N line at
   0.4% of it. Anything between is a mixture: `ambiguous` where either
   form claims 20% of the spectrum, the bar of step 4. A weaker mixture,
   traces of both nitrates, decides nothing here: both forms stay in the
   field, and another reagent can still be called.
4. **Dominance.** The score is the share of the spectrum's whole peak
   intensity the fingerprint claims. The leader's must reach 20%, it must
   have found an anchor, and its brightest ion must rank in the top 5 of
   the spectrum's peaks. Otherwise `none`.
5. **Nitrate signal, TOF only.** A nitrate leader, 14N or 15N, needs its
   anchors' summed area at 100 or more on a TOF. Otherwise `none`: the
   air's own nitrate (MAS-639, below). No floor on an Orbitrap, an unknown
   class or any other reagent.

   **Hydronium, TOF only (version 5, MAS-1607).** A PTR's reagent is the
   air's own protonated water. So `PTR_H3O` is a candidate on a TOF alone,
   and leaves the field before the margin is read where another reagent's
   score reaches 20%: that source's water is its background, and no call an
   earlier version made is lost to it. As the leader it needs the bare ion,
   H3O+ or its 18O form scaled to it, at least as tall as its tallest
   hydrate anchor. Otherwise `none`. A drift tube whose hydrates out-weigh
   the bare ion is not called. The corpus's one positive TOF file reads
   `none`, hydronium at 0.06% of it, and its negative ones read as before.
6. **Margin.** The leader's score must be twice every other's. Otherwise
   `ambiguous`.
7. Otherwise the profile.

**What is stored, and where.** `sample_file.binding_evidence`, one entry per
polarity:

- `bound`: the mode that bound the polarity, the rung its sample records
  (`bound_by`), and the profile that mode's mechanisms name, read as
  assignment reads a sample's (`detect_reagent_profile`). Null on a parked
  file.
- `agrees`: whether the call names that profile. Null where there is no
  call or nothing was bound.
- `detection`: the rules' version, every threshold and both windows of
  each instrument class, the decision, the profile, the score, the reasons
  in words, the peak count and scan ranges, and per candidate its score,
  its anchors in range and found, and its brightest ion, each with its
  rank.

On the file, not on the stream rows the table of 4.4 plans it on: a TOF file
and a parked file have no stream rows, and a binding is made per polarity
until phase 4 carries it to the stream. Deferred like the acquisition
record, so no listing, route or sample view carries it. Every run that binds
or parks a file writes it, and a run that cannot read the spectrum clears
it, so an earlier run's evidence never stands beside another binding. A call
that disagrees with the binding is an INFO line in the log; nothing else
reads it. `backend.chemistry_detection = "off"` stores nothing; the default
is `"audit"`.

**Measured on the corpus** (2026-10-26), the core and heavy tiers, 249
files, with the composite cut on. The rules were worked out on develop at
`3c2097f1b`, replayed and kept, the detector reading every file polarity's
stored peak list; the figures below are what a replay of the branch stored
in `binding_evidence`, on the axis as acquired. That replay's peaks, matches
and routing are bit-identical to develop's (`corpus compare`), and its
`corpus check` passes.

- **Labels**, as in 2.3: a file its token routes has the chemistry its
  mode's mechanisms name. The eleven polarities whose mode is named ambient
  count as ambient, whatever their mechanisms: on an Orbitrap an ambient
  mode declaring electron transfer would otherwise read as the
  charge-transfer source.
- **The unit is a file's polarity**, which is what a binding binds. 196 are
  labelled: 182 of a chemistry with a fingerprint and 14 without (eight
  ambient negative, three ambient positive, three protonation). 45 more
  belong to parked files and carry no label.

| On the 196 labelled polarities | Rules as first written, read off develop's calibrated peak lists | As built, as the pipeline stored it |
|---|---|---|
| Calls | 96 | 92 |
| Wrong calls | 6 | 0 |
| Precision | 93.8% | 100% |
| No call | 100 (51%) | 104 (53%) |
| Ambient negative called nitrate | 5 of 8 | 0 of 8 |
| 15N-nitrate called 14N | 1 | 0 |
| The 2.3 probe, for scale | 70 calls, 6 wrong or doubtful, 54% no call | |

- **Why there is no call.** Of the 90 polarities of a fingerprinted
  chemistry left uncalled, eight held no peaks, and 70 recorded none of
  that fingerprint's anchors: the EASY-IC methods scanning m/z 40-160 or
  40-200, below the beam ion at 202; the uronium methods starting at m/z
  122 or 125, above both urea ions; the 15N-nitrate methods starting at
  128; the nitrate windows of m/z 65-120 and 150-800. Of the 104 left, 92
  were called; three were too thin, three were 15N mixtures, and six fell
  short of the bar.
- **What changed from the rules as first written:**
  - four of the five ambient negative spectra called nitrate held one to
    three peaks, nitrate and its dimer at the noise floor: the size rule;
  - the fifth, a TOF spectrum, spread its signal over 1,392 peaks. Its
    nitrate ions were 44% of the 30 brightest peaks' intensity, which is
    where the first rules read the score, among correct uronium and
    15N-nitrate calls at 44% to 50%; they are 17% of the whole spectrum,
    against 26% for the lowest correct call: the score over the whole peak
    list;
  - the 15N file called 14N carries 15N at 19% of its 14N, fifty times
    natural abundance - a mixture, not a 14N source: the asymmetric label
    ratio;
  - two bromide spectra went uncalled, not wrong: in one the range starts
    at m/z 82, above the monomer, and the dimer ranks 18th; in the other
    the monomer ranks 6th. Br3- ranks 3rd in both: the rank is now the
    brightest ion's, not an anchor's;
  - the first replay of the branch, reading the axis as acquired as the
    pipeline does, lost nine correct calls the calibrated peak lists had
    given, and two on parked files: six Orbitrap spectra whose anchors sat
    20 to 31 ppm out and five TOF spectra 70 to 160 ppm out, outside anchor
    windows of 20 and 50 ppm. The windows were 50 and 200 ppm since, and
    the TOF's is 300 ppm since version 2. Every call of the corpus
    survives a shift of its whole calibrated spectrum by 30 ppm
    (Orbitrap) or 150 ppm (TOF) either way.
- **These are in-sample figures.** The thresholds were set on the spectra
  they are measured on, and the corpus has one ambient TOF spectrum and one
  15N mixture. Two thresholds sit close to the confusions they hold off:
  a score bar of 15% calls that TOF spectrum nitrate, and a natural ratio of
  0.2 calls that mixture 14N. Moving any other threshold to about half or
  twice its value (30 peaks to 10 or 100, rank 5 to 3 or 10, margin 2 to
  1.5 or 3, labelled ratio 5 to 3 or 10) loses at most nine calls and makes
  none wrong.
- **On parked files** it calls 19 of the 45 polarities - nitrate 7,
  bromide 6, uronium 2, 15N-nitrate 2 and the beam once in each polarity.
  Nothing labels them, so their accuracy is not known.
- **Against method binding.** On the same replay the learned bindings agree
  with every token on all 182 files their methods could place, and 34 files
  report no method name to place them by. That is in-sample too: the
  bindings were learned from those files. On the corpus the detector ties
  method binding's precision; it does not beat it.

**Read on production** (MAS-501, 2026-11-03): a read-only job over every
site's `binding_evidence`, aggregates only, under release 1.15.0. Rules
version 1 throughout. The evidence covers one to six days of processing,
2026-10-28 to 2026-11-03.

| Site | Class | Days | Polarities | Calls | Wrong | Wrong calls | Gate (1%) |
|---|---|---|---|---|---|---|---|
| A | TOF | 6 | 574 | 149 | 3 | 2.0% | **fails** |
| B | TOF | 1 | 4 | 4 | 0 | 0% | too few calls to say |
| C | Orbitrap | 2 | 114 | 31 | 0 | 0% | too few: 0 of 31 bounds the rate at 9.2% |
| D | Orbitrap | 6 | 13,044 | 12,696 | 0 | 0% | holds: 0 of 12,696 bounds it at 0.024% |
| E | TOF | 2 | 23 | 0 | - | - | nothing to judge |
| F, G | - | 0 | 0 | 0 | - | - | no file processed since the audit shipped |
| H | - | - | - | - | - | - | not read: the job did not run there |

The bounds are one-sided 95% (for none wrong of *n*, 1 - 0.05^(1/*n*), about
3/*n*). Every polarity read was bound by a higher rung: none was parked, so
on these days rung 5 would have had nothing to bind. No ambient-ion mode
agreed with a call, so counting those as wrong changes no rate.

- **Site A's three wrong calls are one confusion**: nitrate called on
  spectra its token bound to an ambient-ion negative mode, on a TOF that
  also runs bromide and nitrate modes. The binding is right and the
  detector wrong: nitrate is the air's own negative ion, and the 15N line
  stands at natural abundance. No rule of version 1 holds it off. The
  spectra hold 100 to 300 peaks, past the size rule; nitrate takes 31%,
  41% and 63% of their intensity, past the bar; its brightest ion ranks
  first; no other fingerprint comes within a tenth of it. Two of the
  three clear rung 5's 0.4, so the bar's footing below - 0.17, the highest
  score of a spectrum without a reagent - does not hold on production. A
  nitrate bar of its own would not do either: 20 of the same instrument's
  22 correct nitrate calls score 0.36 to 0.5. The guard a later rules
  version needs is one that tells the air's nitrate from a nitrate
  source's (#2846).
- **The same TOF is barely read.** 425 of its 450 polarities called
  nothing, nearly all scoring under 0.1, among them 182 bound to bromide
  and 178 to nitrate; another TOF at the site called all 122 of its nitrate
  polarities at 0.95. Its wrong calls found their anchors 100 to over 200
  ppm out, at the edge of the TOF window: most likely its axis as acquired
  sits there or beyond, and a bromide spectrum of another TOF, shifted by
  hand, loses its call at 200 to 250 ppm. Not a wrong call but lost
  coverage: that instrument's part of the site's rate rests on 25 calls,
  not 450 polarities (#2847). Confirmed and fixed below (MAS-640).
- **Nothing else disagreed.** Site D's 12,696 calls, uronium on its positive
  polarity and bromide on its negative, all agree; the EASY-IC beam was
  called six times, all agreeing. Site C's calls on three Orbitraps and site
  B's four on one TOF agree. On site C, 50 polarities were bound with no
  rung recorded on their sample; their calls agree too.

**Verdict.** The production gate fails at site A, and the rules need a
new version, one with the ambient guard, before rung 5 binds there or at
any site whose TOFs run ambient-ion modes (#2846). It holds at site D. The
other sites are too thin to say: a read after some weeks of processing, of
the rules with the ambient guard as well, is what decides them.

**The TOF axis read on production** (MAS-640, 2026-11-05): a second
read-only job, over the pre-calibration axis error each TOF file's fit
stored, beside the detector's evidence, at sites A, B and E.

- **The TOF that called almost nothing sits past the window.** Every one
  of its 566 fitted files that list their calibrants reads high, +181 to
  +245 ppm, median +210, the same in every mass band under 300 Th. Its
  axis moved: the fit's median error was about 95 ppm from August to
  October and about 210 ppm in November.
- **The calls end where the anchors leave the window.** Where the axis
  read 175 to 200 ppm out, 26 of 52 bromide polarities and all 39 nitrate
  ones were called, their anchors found at +182 to +198 ppm. Where it
  read 200 to 250 ppm out, 0 of 222 bromide and 29 of 253 nitrate
  polarities were; every one left uncalled found no anchor at all.
- **The other TOFs** read 5 to 128 ppm out (median). The largest fitted
  error on the three sites is 282 ppm, in one file.
- **Version 2 widens the TOF anchor window to 300 ppm**, the owner's call
  between that, a wider offset pre-search and no change. It is a fixed
  edge again: an axis past 300 ppm loses its calls the same way.
- **On the labelled corpus** version 2 calls exactly what version 1 does
  on the axis as stored, and with every TOF spectrum shifted by 150, 200
  or 250 ppm either way it keeps all 92 calls, none wrong; version 1 keeps
  88 at 250 ppm. At 300 ppm it keeps 91, at 350 ppm 88. On the parked
  TOF spectra, which nothing labels, the wider window lets three thin
  spectra that call nothing at their own axis call nitrate at 0.20 to
  0.23 once shifted by 200 to 300 ppm: an anchor found 200 to 300 ppm off
  a peak no reagent made. That is the confusion the ambient guard (#2846)
  is for, and on a TOF read this far out it has more room.

**The ambient guard** (MAS-639, 2026-11-10): a third read-only job
re-read every negative TOF spectrum of the audit at sites A, B and E with
the site's own reader, and ran rules versions 1 and 2 on it. Site A
delivered, 1,590 polarities on three TOFs. Site B's spectra all failed to
read, and site E's job did not start.

- **Version 2 would have made it worse.** On the TOF of the three wrong
  calls, 232 polarities are bound to an ambient-ion mode. Version 1 calls
  nitrate on 47 of them, version 2 on 195: their axes sit 176 to 265 ppm
  out, and the wider window finds the air's nitrate.
- **Only the signal separates them.** Ambient spectra called nitrate
  against the 832 nitrate sources of the site, and the 3 of the corpus:

  | Feature | Ambient, called | Nitrate sources |
  |---|---|---|
  | NO3- area, log10 | -0.14 to 0.54 | 3.32 to 4.11 |
  | Whole spectrum's area, log10 | 0.46 to 0.91 | 3.83 to 4.42 |
  | Five brightest peaks' share | 0.27 to 0.72 | 0.51 to 0.98 |
  | Nitrate score | 0.20 to 0.65 | 0.44 to 0.95 |
  | HNO3.NO3- over NO3- | 0 to 0.14 | median 0.80; 0 in 50 of them |

  The shares and the score each lose a corpus source rich in sample ions.
  The dimer ratio, the peak count and the air's other ions (sulfate,
  hydrates) overlap.
- **Version 3 adds the floor**, the owner's call between it, the same floor
  on the whole spectrum, a spread guard, a higher nitrate bar and a routing
  rule: a nitrate call on a TOF needs its anchors' summed area at 100,
  about 1.5 decades from each side. It keeps every source measured and
  drops every ambient call. It is not unit-free: it holds while TOF areas
  are read in the same units on every reader. Site B was measured later,
  and site E had nothing to measure (below); the floor holds at site B,
  which is a check, not a gate.

**The floor at sites B and E** (MAS-814, 2026-11-24): a fourth read-only
job re-read every negative TOF spectrum of the audit at sites B and E with
the site's own reader, and ran rules versions 1, 2 and 3 on it. It counts
first why a read fails, then the log10 of the nitrate anchors' summed area
(NO3- and HNO3.NO3-), the quantity the floor tests, per TOF and per mode
the polarity is bound to.

| Site, TOF | Bound to | Polarities | Anchors' area, log10: min, p5, p50, p95, max | Under 100 | Nitrate calls v1 / v2 / v3 |
|---|---|---|---|---|---|
| A, one TOF (MAS-639) | ambient-ion mode, called nitrate | of 232 | -0.14 to 0.54 (NO3- alone) | all | 47 / 195 / 0 |
| A, three TOFs (MAS-639) | nitrate source | 832, and 3 of the corpus | 3.32 to 4.11 (NO3- alone) | none | |
| B, TOF 1 | nitrate mode | 885 | 3.56, 3.86, 4.20, 4.27, 4.27 | 0 | 885 / 885 / 885 |
| B, TOF 2 | nitrate mode | 814 | 3.90, 3.99, 4.85, 5.01, 5.05 | 0 | 686 / 688 / 688 |
| E | none found | 0 | | | |

- **Site B reads now.** All 1,699 negative TOF polarities on its two TOFs
  read, against the 106 that failed as not found in MAS-639's read. Its
  stored answers are rules version 1, and the job's version 1 reproduces
  1,686 of them; 13 differ.
- **The floor costs site B no nitrate call.** Its lowest nitrate-mode
  polarity sits 1.56 decades above the floor, and version 3 calls exactly
  what version 2 does on both TOFs. Its areas reach the decades site A's
  sources reach, so its reader gives areas in the same units.
- **Site B cannot test the other side.** The site has four ambient-ion
  modes, but no TOF polarity of the audit is bound to one: every one is
  bound to a nitrate mode.
- **TOF 2 leaves 126 nitrate-mode polarities uncalled** under versions 2
  and 3; version 1 leaves 128, and the job does not say whether they are
  the same ones. All have their anchors, at or above the floor, so the
  floor is not why: under version 3 no fingerprint dominates their
  spectrum (`none`, #3586).
- **Site E has nothing to read.** Its audit holds no negative TOF polarity,
  and its filestore is closed to the job's user. The floor is not measured
  there.
- **Verdict.** The floor holds at site B on its nitrate side, the only side
  the site has. Its ambient side still rests on site A alone.

**Authority.**

- Detection stays **audit-only**, for at least one release and until both
  gates hold: wrong calls at or below 1% of calls on the labelled corpus,
  and on a production shadow read per site - the stored evidence of every
  file bound while the audit ran, read where `agrees` is false (MAS-501).
  The first read, above, fails at site A under version 1.
- Then **rung 5 binds** a polarity no higher rung binds, where the call is
  a profile under the rules version measured and its score is at least
  **0.4**. That is twice the call bar, and more than twice the highest score
  any spectrum without a reagent reached on the corpus once it held 30
  peaks: 0.17, the ambient TOF one. 84 of the 92 corpus calls clear it.
  On production an ambient TOF spectrum reached 0.63 (the read above), so
  the bar alone does not keep ambient spectra out.
  The binding is provisional and raises a review item (5.5) (MAS-502).
- **Later evidence** for the many methods that exclude their reagent ions:
  - adduct-pair consistency, i.e. the same neutral seen through two channels
    of one profile;
  - Stage A reference-list hits.

### 5.5 Review, don't gate

- **A provisional binding processes immediately.** The review item goes to
  the device's sponsor and the owners of the instrument workspace.
- **A decision** rewrites the stream's binding, teaches the method binding,
  and flags the affected batches through the existing recalibrate and
  rematch states.
- **Only ambiguous and unobservable streams park.** A parked stream has
  converted peaks but no items; resolving it resumes the pipeline from
  binding.
  - Until rung 4 routes, every file the token binds to nothing parks. Since
    #2167 that is the whole file, at status `needs_chemistry`.

### 5.6 Processing state and notifications

- **State.**
  - `sample_file` gains `processing_status`, `processing_detail` and
    `processing_updated_utc`.
  - The per-stream state lives on `acquisition_stream`.
  - Values: `converting`, `converted`, `bound`, `needs_chemistry`,
    `calibrated`, `calibration_failed`, `matched`, `done`, `failed`.
  - The pipeline writes all but two. `converting` needs a row that exists
    during conversion, and the converter registers the file only after it.
    `matched` needs matching to run as a stage of its own, while today each
    sample is matched and assigned in turn.
  - `queued` marks a file whose processing was asked for again - a
    re-process, or `POST /{id}/process` - before anything of it is
    replaced, so the row never keeps an earlier run's `done` over a file
    being rebuilt.
  - A restart marks the runs it cut short (`converted`, `queued`, `bound`,
    `calibrated`) as `failed`.
  - `sample_file_utc_created` records when the converter registered the file
    (#482). Unlike `processing_updated_utc`, no later stage overwrites it.
  - Every ACQUISITION item the pipeline makes records **how it was bound**:
    `bound_by` (`declared`, `explicit`, `token` or `method`) and, for a
    method, the binding row. NULL on an item made before this existed, and on
    one a person built by hand, where no rung decided anything; neither is
    ever filled in afterwards, by 9.1. Phase 4 carries both to the stream. The
    first fleet measurement (5.7) had to rebuild the token rule in SQL and
    validate it on a sample because nothing recorded it. Shipped in #2254:
    auto-processing is the only writer, the binding column waits for the rung
    that reads one, and `method_binding_id` is indexed because the query that
    reads it reads by binding - which items a binding bound, and whether it
    still names their mode.
  - **A hand edit clears it.** Changing an item's `ionization_mode_id`
    through the item API sets both columns back to NULL: what they answer is
    how automatic processing routed a file, and an edited item is not that.
    Leaving them would credit a token with a mode somebody typed, and on a
    method item the binding would then name a different mode from the item -
    the same shape a re-pointed binding (5.3) leaves behind, so a hand edit
    would read as one.
  - **Read, never taken.** Both columns are returned with every serialised
    item: by the item routes, and through `sample_view`, which backs
    `GET /api/samples`, a sample's socket events and the answer to creating
    an item. No model a route reads a request into has either field, so a
    request cannot claim a rung for an item nobody routed; a structural test
    walks every route's request models to keep it so.
  - **A kept mode keeps its rung.** A file no token binds is re-processed
    under the modes its own items held, and that path is not only the file
    somebody chose a chemistry for: a file a token bound months ago reaches
    it once that token has been renamed or deleted. So each kept mode carries
    the rung its item recorded, NULL included, and the file's method learns
    nothing from the run. Copying a decision forward is nobody's decision -
    calling it `explicit` would say a person vouched for a chemistry nobody
    was asked about, and teaching from it would both claim a strength nobody
    gave and let a re-processed batch build a run (5.3) back toward the row
    those files were bound under.
  - **A person's choice is kept whatever binds the file now.** A file whose
    kept modes are all `explicit` is re-processed under them ahead of its
    acquisition record and of its name, and neither is read. A token in the
    name used to send such a file back through the ladder, where the record
    or the token undid the choice and the run reported nothing but success.
    A name that matches too much does not refuse such a file either: the
    choice is the remedy the parked file was offered. The items stay
    `explicit`, every status of the run says "Bound to ... as chosen by
    hand.", the one it ends on included, and the method learns nothing, as
    for any kept mode. Every kept mode has to be a choice: an item bound
    before the column existed, or edited through the item API since, is
    NULL and nobody's, and such a file is asked for its record and its name
    as before.
  - The rung is a closed vocabulary (`mascope_backend.binding_rungs`): a
    `Literal` the item models validate and a check constraint on the column.
    The column is only ever read by counting, so a misspelled rung would be
    written and then be missing from every count, which is the one way a
    column like this fails without anything failing. Adding a rung takes a
    migration, and the schema-drift test does not compare check constraints.
- **Notifications** become rows: recipient, kind, severity, payload, read,
  resolved.
  - Processing events for an instrument address the device sponsor and the
    workspace owners.
  - The failure path names its instrument (#1910).
  - A review item is a notification with an action.
  - As built (#2166), a row is a digest.
    - Each `failed`, `needs_chemistry` or `calibration_failed` outcome joins
      the one unread row per person, kind and instrument, which counts its
      files and names the latest.
    - A read row takes no more files; the next one opens a new row.
    - Every file a row took is linked to it (`notification_file`), and the
      row is marked resolved once none of them is left in its state; a
      deleted file leaves its rows with it. The instrument is matched on its
      trimmed lower case, as its workspace is.
    - Adding to and resolving an instrument's rows take one lock on the
      instrument, in the transaction that writes the file's status, so a
      row is never resolved while a file joins it and the status never
      stands without its row.
    - Marking a row read takes the `updated_utc` the reader saw: a row that
      took another file since stays unread. `version` orders the copies of
      a row a browser receives.
    - The uploader is addressed too: for a person's upload the person, for
      an agent's the device sponsor.
- **The file list endpoint** already accepts a device token and returns every
  column. The File Agent's status poller reads the new columns (#2169).

### 5.7 What the first fleet measurement showed

Measured once v1.10.0 was deployed and both backfills had run. Read-only SQL
per site, reproducing the token rule as the code applies it - the token a
substring of the file name, the mode's polarity among the file's, the
instrument scope compared folded - and the method key as 5.3 defines it.

**The reconstruction was checked before any result was read.** Against
`sample_item.ionization_mode_id`, which records what each file actually bound
to, it agreed on 19,999 of 19,999 comparable files in a 20,000-file sample,
with no mismatch. What follows therefore describes the rules as they ran, not
an approximation of them.

**The case for the rung holds, and it is concentrated in one place.** At every
site but one, a filename token already routes at or near 100% of files, so
the method rung would change nothing there. At the exception, 31,842 files carry no
usable token, and 29,161 of those sit on a method whose binding is
unambiguous - about 16% of that server, every one of them a file that parks
for a person today.

**Where a token and a binding both answer, they disagree more often than
expected, and the disagreements are old.** At one site 56% of files over all
time, against 3 files in the last ninety days; at another, several hundred
falling to none. Two sites still disagree on recent files.

**Those disagreements are model churn, not conflicting chemistry.** Each of
the two has a single disagreeing pair in its newest 20,000 files, and in both
the two modes are the same chemistry under two rows - the second created
later, because until recently an existing mode row could not be edited and any
change meant a new row. Older files bound to the older row; the token now
matches the newer one. Read as a signal about routing, the percentage above
mostly measures how much the model has moved.

**The finding that matters is in the design, not the data.** For every
disagreeing file, a binding for that file's own instrument and method key does
exist, points at the older row, and is in state `learned`. Not one is
`ambiguous` - and that is the rule working, not failing. Agreement is judged
on the chemistry (5.3), both rows name the same one, so there was no
disagreement to record and the key is correctly still routable.

What no rule covered is the row. A binding is written once and, while the
chemistry holds, nothing moves it: the mode it points at is the first one its
method was seen with. Seeded from the whole history by
`backfill_method_bindings`, it is therefore anchored to the oldest row of a
chemistry whose rows have since been replaced - so the method rung as built
would route a future file to a row its site has stopped using, while every
state on the binding reads healthy, because by the measure those states use
it is.

**Limits, since they bound what may be concluded.** `signature_class` comes
from the scan-stream census in `.props` on disk, so SQL cannot select the exact
binding row for a given file: the coverage figure is an upper bound, and the
disagreement check joins on the file's own instrument and method key across
every signature class recorded for that pair. The comparison is of mode-row
identity, not of chemistry - which is precisely why the churn reading above
matters rather than being a detail.

**What follows from it** is decision 12, and it is settled: a learned binding
routes below the token (5.2), follows its method's newest row (5.3), and the
table is neither emptied nor windowed. The disagreement the measurement found
becomes a report a person reads before confirming a binding, and the
confirmed binding is the one that outranks the token.

---

## 6. Windows: splitting by time and trace

### 6.1 Rules

| Rule | Cuts | Parameters | Default |
|---|---|---|---|
| `none` | one window per stream | - | **yes** |
| `blocks` | one window per contiguous block of the stream | minimum scans | no |
| `window` | fixed-length windows | length; alignment to acquisition start or to UTC boundaries; minimum scans | no |
| `gaps` | where scan spacing jumps | factor over the median spacing | no |
| `trace` | where a trace crosses thresholds | source, thresholds with hysteresis, minimum dwell, settle trim, state labels | no |
| `changepoint` | candidate cuts on a trace | model, penalty | preview only |
| `epochs` | chemistry epochs (section 6.5) | `declared` or `detected` | no |

Post-processing applies to every rule:

- drop the settle time after each cut;
- drop windows below the minimum scan count;
- merge fragments shorter than the minimum dwell;
- attach labels.

A label maps to a `sample_item_type` (for example `BLANK` or
`INSTRUMENT_BACKGROUND` for a "background" state) and to
`sample_item_attributes`.

### 6.2 Trace sources

| Source | Exists today | Cost |
|---|---|---|
| TIC per scan | `get_tic_per_scan` | cheap |
| Extracted ions (a list of m/z) | `get_peak_timeseries` | on OpenTFRaw, one call decodes every scan's centroids |
| Ratio of two extracted ions | - | as above |
| A trailer value as a series (analog input, FAIMS CV, injection time) | `scan_parameters(n)`, never read as a series | one pass over the scans |
| Instrument status log | `status_log(n)` in OpenTFRaw; returned nothing on the scans probed in the corpus | unverified |
| External CSV (control-program channels) | `mascope_signal.kecu.csv_to_xarr` aligns one onto a store's time axis; nothing calls it | needs the file to arrive (phase 7) |
| Per-scan chemistry scores | section 5.4 run on scan windows | one pass |

Traces are computed during peak detection's own pass over the scans, and
cached on the store's time axis (`trace_<name>`). Preview recomputes a trace
only when its definition changes.

### 6.3 Windows share their stream's peaks

A window does not get its own peak detection. It takes the stream's peak list
and sums the per-peak timeseries inside [t0, t1], which is how
`extract_peaks` already aggregates an explicit window.

For that to be complete, a file that a recipe splits gets **all** its peak
timeseries computed at ingest, not lazily. Today a windowed aggregate leaves
out, with a warning, every peak whose timeseries was never computed.

Two windows of one stream that share a bound, one ending where the next
starts, both read a scan at that time under the part contract (3.2), so they
are not each other's envelope neighbours in peak assignment
(`envelope_fit.share_scans`, MAS-1158); a recipe that wants them to be
neighbours cuts between scans.

### 6.4 Volume

A two-hour TOF file cut into one-minute windows yields 120 items. The daily
batch key stays, so a day of such files is a batch of up to 1,440 samples.
That is the scale the batch views were tuned for when #823 was closed. Even
so, the recipe carries a per-file item ceiling and a minimum window, and
preview reports the count before anything is written.

**Where a window sits in time** (decided 2026-11-22, MAS-109; decision 17 of
[`sample_filters_and_metadata.md`](sample_filters_and_metadata.md)). A
window's sample is placed by the window's start, the file's start plus
`t0`, in the finder, in a time scope and on a chart. Not by the file's
start, which would give the 120 items one instant, and not by the window's
mid-time. `sample_view` exposes `datetime_utc`, `t0` and `t1` apart today
and `mascope_viz`'s `Scope` reads the file's start; both change with the
cut (MAS-93). The rule moves no batch key.

### 6.5 Epochs are streams, windows are not

A cut that changes the chemistry makes a new **stream**. Examples:

- a control program switching reagents inside one file;
- a declared step boundary.

The new stream gets its own detection, instrument function, calibration and
binding, because its spectrum is a different measurement.

A cut that keeps the chemistry makes a **window**. It is cheap and shares the
stream's peaks.

The `epochs` rule is where detection (5.4) is run on time windows rather than
on the whole stream: per-scan scores, a dominant profile per scan, then the
same hysteresis and dwell logic as a trace.

---

## 7. Recipes

- **Scope.** A recipe belongs to an instrument, with a site default above
  it. Instrument names already scope acquisitions by campaign, a
  customer-controlled key that `device_identity_plan.md` keeps.
- **Versioning.** Recipes are append-only and versioned, the same pattern as
  `assignment_calibration`. Every stream and item stamps the recipe version
  that produced it.
- **Body.** A sketch:

```json
{
  "streams": {"msn": "attach", "composite": "auto"},
  "epochs": {"by": "none"},
  "windows": {"by": "none"},
  "chemistry": {
    "ladder": ["declared", "explicit", "method", "token", "default", "detected"],
    "detection": "audit"
  },
  "batching": {"by": ["day", "binding", "what_was_measured"]},
  "limits": {"max_items_per_file": 500, "min_window_scans": 3}
}
```

- **Default recipe.** No epochs, no windows, the full ladder with detection
  in audit mode. A new site configures nothing. What a stream is does not
  appear in a recipe at all: it is the experiment of the method, at every
  site (4.1, decision 14). A composite is stitched by the default map;
  `composite` takes a layout's own boundaries where a site wants them
  elsewhere (4.5, decision 17).
- **Preview.** `POST /api/sample/files/{id}/split-preview` takes a recipe
  body and returns, without writing anything:
  - the streams and their blocks;
  - the epochs and windows;
  - the bindings with their evidence;
  - the item count;
  - the traces to chart.
- **Apply.** `POST /api/sample/files/{id}/split` requires editor rights on
  the instrument workspace.
  - It replaces the file's ACQUISITION items, the same shape as today's
    reprocess.
  - Items a user copied or created are never touched.
  - "Save as the instrument's recipe" mints a new version. Applying it to
    earlier files is an explicit, previewed bulk action.
- **UI.** The Raw files tab gets a chromatogram per stream with the proposed
  windows overlaid and a small editable window table. This replaces phase 3
  of `multi_sample_items_per_file.md`, where
  `DialogSampleOp` gets `t0`/`t1` fields.

---

## 8. Downstream consequences

- **Daily ACQUISITION batches.**
  - The key today is (dataset, name, polarity).
  - When one instrument produces more than one signature class under one
    binding on one day, the name gains the class ("... Nitrate acquisition
    (m/z 40-160)"). The batch ledger's anchors assume comparable spectra.
  - Single-signature instruments keep today's names.
  - A composite file's one item per polarity joins the batch its binding
    and day give, as any file's does; its segments are not batched (4.5).
- **Matching, assignment, calibration candidates, exports and MS2** take a
  scan scope (stream, t0, t1) wherever they take a polarity today.
- **The spectrum and the peak listing carry the segment** of each sample
  and each peak of a composite; the sample spectrum view draws the
  segments apart, with the map's boundaries, and the peak table shows the
  segment (4.3).
- **The profile resolved for assignment** still follows the item's mode. The
  mode now comes from the stream's binding.
- **The SDK** gains the stream on items, and the preview and apply routes.
  Existing calls keep their meaning.
- **FAIR.** The stream signature, recipe version and binding source are the
  provenance the FAIR roadmap asks for ([fair_roadmap.md](fair_roadmap.md), which
  superseded the ionization note's section 7). Exports should
  carry them, and the segment each peak of a composite came from.
- **The reagent-segment normalisation** a composite makes possible - an
  analyte's counts over the reagent ions of the same file - is a consumer
  of the profile's reagent ions (phase 8), not of the stitch.

---

## 9. Compatibility and migration

- **Single-stream files, which are nearly all files:**
  - the stream key is the polarity;
  - stores and items stay byte-identical;
  - no rebuild.
  The demo goldens pin this through every phase: the default recipe splits
  nothing in them.
- **Existing items** keep `stream_id = NULL`, which means today's polarity
  semantics.
- **Multi-stream files already ingested** stay as they were processed until
  someone re-processes them; there is no rebuild script (4.5, 9.1).
- **Tokens keep working** as rung 3, and they teach rung 4.
  - Browser upload stops rejecting token-less names only when the server
    announces the capability. The file then parks rather than being refused,
    the same capability pattern as `files_uploads_under_reported_instrument`.
    Shipped in #2168 as `files_uploads_without_ionization_token`.
- **File Agents need no change.** The status poller and sidecar upload are
  later additions, and older agents stay on today's path.
- **The fleet regression corpus manifest** is re-baselined with an expected
  ladder outcome per file.
  - Its rule, "a file that starts resolving is a regression", was right for
    the token model.
  - Under the ladder, some of its 41 non-routing specimens *should* start
    routing by method binding. Each needs a recorded expectation.

### 9.1 Files already processed stay as they are

Three rules, because the fleet's history was acquired under every state of
this work and must not be reinterpreted by it:

1. **A rule change applies to files processed after it ships.** A file's
   items are rewritten only by an explicit re-process or bind, which run the
   rules current at that moment. Switching a site to the ladder re-binds
   nothing.
2. **Backfill facts the raw file holds, never decisions.** The method name,
   the scan census and the instrument type were facts, and they have been
   restored fleet-wide. A processing status, a registration time, a binding
   rung or a provenance that was never recorded stays NULL, and NULL means
   "before this existed" - the meaning `sample_item.stream_id` already has.
   `backfill_method_bindings` looks like an exception and is not one: it
   reads decisions, but it writes none. What it folds is what the items
   already record, into a table that is a summary of them rather than part
   of any file's own record, and no item is touched. A summary built that
   way decides nothing about the files it was built from - only about files
   that arrive later, which is rule 1. The test to apply to the next
   backfill is not "is the source a fact" but **"does anything a processed
   file says come out different."**
3. **Every file processed from now on records how it was bound** (5.6), so
   the next measurement is a query rather than a reconstruction.

What that leaves in place, and what happens to it:

| Legacy | Treatment |
|---|---|
| Orbitrap files ingested between the reader switch and #2155, with no method name | restored from the file header by `populate_orbitrap_method_file`, run on every server |
| Files converted before the census existed | restored from the retained raw data by `backfill_scan_stream_census`; a few dozen files fleet-wide had no raw data left or could not be read, and stay without one |
| Files processed before phase 1, with no status or registration time | NULL, shown as no status |
| Items bound under the token rule before #2158, or calibrated in the order before #2153 | as bound; a re-process applies the current rules |
| Items bound to one of several mode rows for a chemistry | as bound; the binding follows the newest row for the files that arrive later, and a retired mode keeps its batches |
| Multi-stream files processed before the composite cut: two polarities as two items, several ranges pooled into one spectrum that blends the scan types | as processed; an explicit re-process stitches them under the rules then current (#2328). A site already acquiring composite files re-processes those batches once the cut ships |
| Bindings the backfill read from history (`source = history`) | kept; they carry no per-file rung, and provenance starts with the item columns |
| Files with no acquisition sample | parked, or older than the parked state; an explicit bind routes them under the current rules |

---

## 10. Phased plan

Every phase ships on its own and leaves single-stream files unchanged.
Effort is rough.

### Phase 0: stop losing information (about a week of small PRs)

1. **Restore the Orbitrap method identity.** Shipped in #2155:
   `ReaderBackend.method_file()` in both backends. Its values match between
   the two readers on every readable file of the regression corpus. The
   backfill `populate_orbitrap_method_file` reads only the file header; run
   it with `DRY_RUN=1` first. It needed the instrument-config delete fixed
   first, and #2156 did that (ionization doc Phase 0 item 4).
2. **Record the stream census in `.props`** (`scan_streams`: signature,
   counts, time span, blocks) through a filter parser with tests.
   - Sample `acquisition_parameters` per stream instead of over five scans
     mixed across both polarities.
   - Shipped in #2160: `mascope_thermo.scan_filter` parses the filter and
     `mascope_thermo.streams` takes the census. Each MS1 stream carries
     parameters sampled from its own scans; the whole-file sample stays
     beside them. `lock` is left out of the signature, because the Thermo
     library renders it per scan and OpenTFRaw never does. The one remaining
     difference between the backends is source fragmentation, which
     OpenTFRaw sometimes omits (one file of the corpus).
3. **Flag mixed streams** (the INFO line shipped in #2160, the processing
   detail with phase 1's status columns in #2164). A file with more than one
   MS1 stream in a polarity gets a processing detail and an INFO line, until
   phase 4 handles it.
4. **Fix the token rule**: one mode per polarity. Shipped in #2158.
5. **Route the failure notification** to the instrument room and the device
   sponsor. This is the minimal #1910 fix; phase 1 makes it persistent
   (#2166). Shipped in #2159.
6. **Fix the dual-polarity calibration defect of 2.1.** Shipped in #2153.
   - Every sample of a file is calibrated before any is matched.
   - A file with two calibrating modes is not calibrated at all, and is
     matched on whatever record the file already carries.
   - The full fix is per-stream calibration (phase 4).
7. **Operator tool** `mascope file scans <path>`: streams, blocks, ranges,
   top peaks. This is this design's census as a supported command. Shipped
   in #2161; `python -m mascope_thermo.streams <path>` prints the same report
   as JSON wherever the reader is installed.
8. **Hold back files the match gate refuses** (section 1.2). Found in
   #2170, shipped in #2164.
   - The pipeline skips matching and assignment for a file whose record the
     gate would refuse, as it does for a fit below the quality bar, instead
     of letting the run end on the gate's warning. It used to read the
     record only when a calibration ran or was skipped as shared, and even
     then let a TOF converter record through.
   - Such a file ends `calibration_failed`, and the detail names the missing
     calibrant collection.
   - The gate stays as it is. It also serves the per-sample match route, and
     batch matching reads the same `verified` flag, so relaxing it would
     allow manual matching on an uncalibrated TOF axis that batch matching
     still refuses.

### Phase 1: processing state and review (1-2 weeks)

Steps 6 and 7 of the setup-simplification proposal:

- the `sample_file` processing columns. Shipped in #2164: every stage
  writes its status and a detail for a person, and the detail says when a
  polarity pools MS1 streams. Raw files shows and filters the status, and
  `GET /api/sample/files` takes `processing_status`;
- the persistent notification table with addressed recipients. Shipped in
  #2166: a digest per person, kind and instrument, listed under Needs
  attention in the notifications pane;
- the `needs_chemistry` state and a review list in Raw files, with
  one-click resolution that resumes the pipeline. Shipped in #2167:
  - a file no token binds is parked instead of failed;
  - Raw files filters to it, and **Choose chemistry** binds the selected
    files to one mode per polarity through `POST /api/sample/files/bind`;
  - re-processing, and processing a file on request, keep a file's modes
    when no token occurs in its name. This is the explicit rung of section
    5.2, kept on the file's samples until bindings per file have a table.
    As shipped, a token added later outranked a choice made by hand; since
    the items record how they were bound (#2254), a person's choice is told
    from a kept mode nobody chose, and is kept ahead of the name and of the
    acquisition record alike (5.6);
  - a bind claims each file (`queued`) before its run starts, so a second
    choice for the same file cannot start a second run; a file that has
    samples already is rebuilt under the chosen modes;
  - a claim takes over a file whose run has recorded no stage for
    `STALLED_AFTER` (a day): a worker restart leaves such rows, and only a
    full restart marks them failed;
  - a rebuild replaces only the pipeline's own samples, the ACQUISITION
    items of ACQUISITION batches in ACQUISITION datasets of system
    workspaces. A file with a person's sample keeps its calibration when it
    is bound, and re-processing still refuses it;
  - a run binds a file before it clears anything of it.
    `auto_process_sample_file` clears what an earlier run left - and, for a
    rebuild under chosen modes, resets the m/z calibration, once per run -
    only once an attempt has bound the file, still on every attempt and
    ahead of every item, since `create_acquisition_batches_and_items` does
    not look for existing ones. A run that parks a file therefore leaves it
    the samples it has and the calibration they were matched on: a mode
    chosen for it deleted, or a token changed, while the run waited behind
    the ingest gate. Its status is `needs_chemistry` all the same - it
    needs one, and choosing it rebuilds the file - and its detail adds that
    its samples are an earlier run's. Not samples an earlier attempt of the
    same run made before it failed: those are partial, and a retry that
    parks the file clears them. Re-processing hands the run its own
    rebuild - the calibration reset, the peaks detected again (step 8 of
    phase 3) and every sample item cleared - which the run awaits in the
    same place, once and only when it has bound the file, so a file it
    parks keeps its samples, its calibration and its peaks too (#2347);
- the upload capability flag. Shipped in #2168: `GET /api/version`
  and the pairing start response carry the server's capabilities
  (`mascope_backend/capabilities.py`), and the browser lets a token-less name
  through when `files_uploads_without_ionization_token` is announced;
- the agent status poller, in the next agent release. Shipped in
  #2169: after each upload the agent reads its file's row from
  `GET /api/sample/files`, by the name the file had on its machine
  (`source_filename`) among the files its device uploaded (`uploaded_by_me`)
  and the server registered since the upload (`registered_within`, on the
  server's clock), at a widening interval for
  up to three hours, and logs a line for each status it sees. It asks only a
  server that announces `files_listed_by_source_filename`, which it reads
  from `GET /api/version` with its device token.

Needed before any rung can be provisional or park.

### Phase 2: method bindings (1-2 weeks)

- **Schema:** `method_binding`, the ladder with rungs 1-4 and parking,
  learning from tokens, conflicts as review items, and the backfill from
  history. The table and the learning have shipped: every file that binds on
  a declaration, a person's choice or its token records what its method was
  seen running, keyed on (instrument, method key, signature class) as section
  5.3 defines them, with both riders in force - unanimity to route, and a
  constant configuration name treated as no method name. `backend.method_binding`
  is `"shadow"` by default, which learns the rows and reads none of them
  back - `"route"` adds the rung of item 3. The backfills are
  `mascope prod db script run backfill_scan_stream_census`, which gives the
  Orbitrap history a signature class to be keyed on, and then
  `mascope prod db script run backfill_method_bindings`. Both have run on
  every production server, and the first fleet measurement is in 5.7. The
  operator's view of the switch, the two backfills and the report is
  [maintaining.md](../maintaining.md#method-bindings) since 2026-10-22. What
  remains, in order:
  1. ~~provenance on every ACQUISITION item (5.6), one migration~~ - done
     in #2254;
  2. ~~the learner and the backfill follow the newest row (5.3)~~ - done in
     #2255; the backfill is still to be re-run on every server, which it
     merges into what shadow learning has made since v1.10.0;
  3. ~~the rung, behind `backend.method_binding = "route"` per site~~ - built
     in #2264: `bindings.resolve_modes_by_method_binding`, tried only after
     `NoTokenMatchError`, so an ambiguous name still falls through to the
     configuration it is. One binding per polarity and every polarity must
     answer, with six guards - a constant method name, an unknown signature
     class, a key seen with more than one chemistry, a deleted mode, a mode
     scoped to another instrument, and a mode whose polarity was edited after
     the binding learned it - each returning both the sentence the file's
     `needs_chemistry` detail carries beside the token's AND the remedy for
     that guard, which differs: one choice is enough for a method never seen
     before, several for a binding whose mode no longer applies, and a token
     is the only answer for an instrument that reports one method name for
     every acquisition. Bulk re-processing
     reaches the rung too: a parked file with no samples goes through
     to the pipeline rather than being refused on its name, which is what
     selecting the parked files and pressing Re-process does, and its method
     is not asked first, since such a file has nothing a run could cost it.
     A file whose samples are still there under modes that no longer bind
     it - a mode deleted since leaves them with none - has: a run the
     method cannot place only parks it, which says less than the method's
     reason and remedy. So where the rung is on, both re-processing and processing one file on
     request (`POST /api/sample/files/{id}/process`) ask the rung for such a
     file first, as the run asks it, on the file's scan-stream census: a
     file its method binds is started with no modes of its own, and the run
     asks again and rebuilds it; one the method declines is refused with the
     method's reason and remedy, and left as it is. That is how a site that
     chose a chemistry for one file of a method, as the remedy for a method
     never seen says, has the rest rebuilt from Raw files. Processing on
     request asks before it claims the file. Re-processing asks for each such
     file just before it claims it, in the loop that rebuilds the batch, and
     not with the checks in front of the batch: every file ahead of it that
     its record or its token binds teaches its method's binding as it is
     bound - a person's choice travels as kept modes, which teach nothing -
     and one that shows the key a chemistry it has not been seen with makes
     the key ambiguous, so an answer from before the batch started can be
     out of date by the file's turn. The files are taken in the order the
     request names them, so which are ahead of a file is the request's to
     say, not the database's. Where the rung
     is off, such a file is refused, and with the rung on or off so is a
     file with samples and an ambiguous name, which the rung never answers:
     each says at once why the run would park the file, and leaves it as it
     is. Samples that cannot be read, and a method that cannot be asked,
     leave a re-processed file as it is and fail a request. The run binds a
     file before it clears anything of it (phase 1), so a run that parks a
     file after these checks - started behind the ingest gate, with a mode
     deleted, a token changed or the binding moved in between - keeps its
     samples. So does a file re-processing parks that way, whose reset, peak
     detection and clearing are the run's, behind its binding (phase 1). A
     file bound
     this way teaches its binding nothing, and its items record
     `method_binding_id`, which is checked against the table as the item is
     created rather than trusted from the earlier read: `ON DELETE SET NULL`
     only rewrites rows that already exist, so a binding deleted between the
     read and the insert would otherwise fail that file's processing on the
     foreign key. A vanished id is dropped and the rung kept;
  4. ~~a disagreement report, a db script listing the keys whose binding row
     differs from what the token maps to today~~ - built in #2267 as
     `report_method_binding_disagreements`: for every binding, what the files
     of that method bind to by their token and what they would bind to by
     their method, over a bounded number of the newest files. It writes
     nothing, and declares that to the script runner, which then takes no
     pre-script dump for it - a report is read before and after every change,
     and a restore point for a change it cannot make would be paid for per
     reading. Both answers come from the code the pipeline
     uses - the token rule, which gained a parameter so that asking it about
     many files is not a query per file, and the rung itself with its six
     guards - because a report that re-implemented either would eventually
     name a disagreement production does not have. It asks the rung about
     every file read, including the ones a token names, which the pipeline
     never does: those are exactly the files a confirmation would move, since
     a confirmed binding sits above the token. Beside the disagreements it
     reports what only the binding answers (the files `route` would bind and
     `shadow` parks), the keys following a move that has not landed, the keys
     a guard holds back and why, and the files whose name matches two
     chemistries, which park whatever the bindings hold. It is the seed of
     the confirm flow that fills rung 2;
  5. the switch, on the internal server first, the one site with token-less
     files to gain; then the rest, where it changes nothing today and primes
     every new method.
- **Per-instrument modes (#1463):** an ionization mode may belong to one
  instrument, which filters what its file names are matched against. Not the
  instrument-default rung this item once named - section 5.2 records why that
  was dropped.
- **Defaults:** the seeded
  system-owned modes. The modes have shipped: eleven chemistries, drawn from
  what the fleet actually runs, each with a `system_key` that reads the same
  on every server. They arrive with no token, left out of the ionization
  listing until a deployment adopts one, and since MAS-312 with collections
  of their own where the chemistry has a reagent (phase 8); a deployment
  owns only the collections it points them at.
  `mascope_backend.ionization_catalogue` holds the catalogue and
  `db.admin.ionization.ensure_system_modes` creates it at each start: first
  the ionization mechanisms Mascope ships, the modes' own and every channel
  an assignment profile can open, each built with the target ions of the
  compounds already in the library (assignment quality plan, step 3.3e and
  decision 28), and then the modes, so a fresh server holds all eleven from
  its first start. A mechanism's identity across servers is its standard
  notation; its id is the server's own, and a mechanism a server already
  held keeps its row.
- **Gate:** a replay of the fleet corpus. Every token-routed file binds to
  the same mode. Files of known methods route without their token. Each
  outcome matches the re-baselined manifest.
- **Result:** a file named anything routes if its method has been seen
  once, and a file whose method is new parks for one click. The rest of the
  setup win is phase 8.

### Phase 8: chemistry profiles as the unit (2-3 weeks, beside phases 3 and 4)

Numbered after the phases it follows in this note. Built after the stream
first cut, or beside it when there are hands for both (decided 2026-10-05:
the cut leads, because sites are waiting to acquire several ranges in one
file and nothing waits on the profiles). It is where the setup win of the
original proposal is delivered. Every item keeps a site's own modes working
unchanged.

- **Complete the profiles.** *Built (MAS-312), as described in the next
  paragraph but for two points: the collections are global rather than in a
  system workspace, since the acquisition datasets live in one workspace per
  instrument and a batch takes only a global collection or one of its own
  workspace; and the four chemistries with no reagent in the library
  (protonation, deprotonation, the two ammonium ones) get none. An edit is
  told from the seed's own collection by a digest of its content against
  the ones releases seeded (`ionization_catalogue.SEEDED_BEFORE`). A
  mode's current version is pointed at them in place while no sample is
  bound under it, and otherwise takes them as its next version (4.3), so
  samples processed before keep the version their results came from.* Each
  seeded chemistry gets a system-owned
  calibrant collection and a diagnostic collection, seeded at start beside
  its mechanisms from the reagent-ion library
  (`mascope_tools.composition.reagents`), in the system workspace the
  acquisition datasets already live in. The calibration fit reads its anchors
  through one function (`_resolve_calibration_isotopes`), so a profile's
  collection needs no pipeline change. Orbitrap wants one anchor and TOF
  three spread across the range, and a reagent cluster series spans it. The
  further tiers of the original proposal - background ions, self-consistency
  - come later, if the reagent ions prove insufficient for a chemistry.
- **Ship the standard methods and their catalogue.** A method file per
  chemistry and instrument type, and `mascope_backend.method_catalogue`
  beside the ionization catalogue, with the rules of 5.3: content hash first,
  name as the fallback, a noted rather than refused signature mismatch,
  distinct TOF names. The existing drafts are the input; each entry needs
  the file name, the chemistry, the polarity, the scan events with their
  ranges and resolution, and the instrument type. The pipeline consults the
  catalogue in rung 4 when the instrument has no binding for the key yet,
  and writes the binding with source `catalogue`.
- **A complete profile is listed from the start**, marked as shipped, and
  "adopted" stops being a state: adopting a profile is choosing it for a
  file. The `include_system` switch goes with it.
- **A Chemistry surface for regular users, Advanced for the rest.** Profiles
  first, each with what it has routed. The site's own modes, tokens,
  mechanisms and collection overrides move under Advanced. Choose chemistry
  lists the profiles. Storage keeps its names and tables; only what the
  browser calls things changes.
- **Cold start without the advanced path.** The catalogue covers a site on
  a shipped method; a site on its own method parks once and clicks once. One
  read-only measurement decides whether more is worth doing: how many of the
  fleet's method names contain a reagent word. If most do, a profile carries
  recognition hints matched against the method name, and a first contact
  becomes a confirmation rather than a choice; a hint binds provisionally,
  and a person's click confirms. Detection (phase 5) adds its suggestion
  later, when it comes.
- **Batches are named after the profile**, not after the site's mode, for
  batches created after the change; existing batches keep their names. A
  site retires a custom mode with a profile as its successor: its items and
  batches stay, and only files processed afterwards follow the profile.
  Renaming a mode in use is refused today because the batch carries the
  name, so succession is the cheaper fix than renaming.
- **Gates:**
  - a fresh install processes its first file end to end after one click:
    routed to the profile, calibrated on its anchors, matched, with no mode,
    token or collection created by hand;
  - the demo goldens are unchanged, and the demo's own modes and batches keep
    their names;
  - a site with tokens sees no change in routing.

#### The target model the profiles grow into

*Carried here on 2026-10-22 from section 4 of `ionization_method_config.md`, the ionization
and acquisition-method redesign of 2026-07, when that note was retired. Of its five rows,
`AcquisitionMethod` and `MethodBinding` have their first concrete pieces in
`acquisition_stream` and `method_binding` (phase 2; section 13), with the routing order of
4.5 revised by 2.4 and 5.7; `Instrument` and `IonizationSetup` are built (MAS-300, "As
built" below each; MAS-255 is the decision that found the gap), and so is the structured
`Adduct` (MAS-318, the assignment quality plan's step 4.6). The notation of 4.4 shipped as the
assignment plan's step 3.3b. The text is the proposal as written, with what was built
after it.*

*The two decisions the retired note's section 10 asked for before its Phase 1, answered
2026-10-27:*

- *Scope of a setup (its decision 1, MAS-350): **global, with the optional instrument
  scope** a mode already has (#1463). A seeded profile reads the same on every server,
  and a site's own mode can name its instrument. The chemistry context's scope
  (`chemistry_profiles.md` section 11, decision 1) is another question - per run against
  a batch or workspace default - and stays open there.*
- *Migration (its decision 2, MAS-351): **mint version 1 for every existing mode and
  repoint**, no compatibility shim. Every existing mode became its own version 1, and the
  references to it - sample items, run configs, calibration curves - name it.*

##### 4.1 `Instrument` - promote to a first-class row

Today an instrument is `SELECT DISTINCT sample_file.instrument`, where the name
is `filename.split("_")[0]`. Delete the last file and the instrument
evaporates - along with any metadata about it. Meanwhile the epic wants to hang
calibration curves off it.

```
Instrument
  instrument_id, name (filename-derived key, kept for back-compat)
  instrument_type (orbi | tof), vendor, model, serial_number, software_version
  cv_term            -- PSI-MS, e.g. MS:1000449 (LTQ Orbitrap)
  created_utc, last_seen_utc
```

Model is available from the reader today and discarded. **Serial number and
software version are not** - the retired note's 6.1 explains why: they are reachable only on the optional
pythonnet/DLL backend, and getting them on the default path is new binary-format
work upstream. Make those columns nullable and treat them as a later fill.

Promoting the row is still worth it on its own: it also satisfies the FAIR
requirement that metadata outlive the data it describes.

**As built (MAS-300).** The `instrument` table, one row per distinct name, spelled
exactly as the files spell it (as `GET /api/instruments` groups them), with
`instrument_type`, `vendor`, `model`, `serial_number`, `software_version`, `cv_term`,
`created_utc` and `last_seen_utc`. Registering a file makes or touches its row
(`api/new/instruments/registry.py`): the converter now records the model a Thermo file
names (`instrument_details()["Model"]`, props `instrument_model`) and the class and
vendor follow from the reader; a TofDaq file names its digitizer, not the instrument, so
it gives no model. Serial number and software version stay NULL on the default reader,
and `cv_term` waits for MAS-29's mapping (MAS-353). Every table that names an instrument
(`sample_file`, `dataset`, `dataset_tombstone`, `ionization_mode`, `method_binding`,
`instrument_function`, `agent_device`, `notification`) carries `instrument_id` beside
its `instrument` string, written wherever the string is; the migration made a row per
distinct string and linked every row. The strings stay, and every read still uses them.
`assignment_calibration.instrument` is the instrument class, not a name, and links none.

##### 4.2 `AcquisitionMethod` - observed, immutable, auto-created

"What the instrument was told to do." Created automatically on ingest, keyed by
a stable identity taken from the file.

```
AcquisitionMethod
  acquisition_method_id, instrument_id
  method_name          -- e.g. "Standard_HCD.meth"
  method_hash          -- content hash; the real identity
  polarity, mz_range_low, mz_range_high
  resolution_setting, scan_type, source_type (cv_term)
  method_text          -- TEXT, verbatim, provenance
  method_params        -- JSON, opportunistically parsed
  source               -- extracted | uploaded | manual
  first_seen_utc
```

This is where the "upload a method file" idea lands (the retired note's section 6; the first
concrete piece is `method_binding`, 5.3). Its most
valuable property is not the parsed fields but the **stable identity**, which is
the correct routing key and replaces the filename token.

##### 4.3 `IonizationSetup` - the evolved ionization mode, versioned

The human-supplied interpretation layer. Renamed because "mode" now reads as
polarity to most users, and because the scope genuinely widens.

```
IonizationSetup (append-only versioned)
  setup_id, version, is_active, supersedes_id
  name, description
  polarity
  adducts[]              -- ordered, structured (4.4), each with an optional prior
  charge_states_allowed  -- finally more than +/-1
  reagents[]             -- custom elements WITH purity as config, not a constant
  calibration_collection_id, diagnostic_collection_id
  overrides              -- optional: mass range of interest, tolerance,
                         --   formula element ranges, tier bands
  created_by, created_utc
```

Versioning is the load-bearing change. `AssignmentCalibration` is already
append-only with an `is_active` flag - this is the same pattern, and it closes
the reproducibility hole the retired note's 2.3 named (two runs with the same recorded
config differing because an admin edited the adduct panel in between). Every `PeakAssignmentRun`, match run and calibration stamps the
`(setup_id, version)` it used.

**As built (MAS-300).** On `ionization_mode` rather than a renamed table: each row is
one version (`version`, `is_active`, `supersedes_id`; `api/new/ionization/modes/versions.py`).
An edit of what a run computes from - polarity, mechanisms, either collection, the
labelled reagent's `label_purity` - inserts the next version and marks the edited one
inactive; a rename, a token or an instrument scope is edited in place. A sample item
keeps the version it was bound under, and a re-process moves it onto the current one
before reading its mode: a rematch or recalibration (what the edit flags its batches
for), an assignment run, a re-bound or re-processed file. Method bindings follow the
edit; routing, listing, token and system-key uniqueness and seeding see current versions
only; the listing gives each its earlier ids (`superseded_ids`). An edit flags the
batches of samples under any of the mode's versions, and locks the row it edits, so two
edits at once cannot both mint a successor. An earlier version holds a mechanism or a
collection against deletion only while samples are bound under it
(`versions.still_held`). The batch ledger and
batch alignment group samples by setup, keyed by its first version. A run records
`config.ionization_setup` (`{ionization_mode_id, version}`; server state, not a
`PeakAssignmentConfig` field), and a confidence curve records the setups its labels were
scored under (`assignment_calibration.ionization_setups`); the lookup warns when a run's
setup is not among them and applies the curve - the "record it" form of the retired
note's 8.2, before the setup joins the key. `label_purity` replaces the module constant
wherever the engine read it, through the purity in effect a run sets from its sample's
setup (`custom_elements.labelled_purity`). Allowed charge states stay +/-1 until the
structured adduct (4.4, MAS-318) can express another.

##### 4.4 `Adduct` - structured, replacing the notation string

The current model is one `String(256)`. It had **two different parsers**
(`target_ions_compute._mechanism_parts` and
`mascope_tools.composition.utils.parse_ionization`), whose grammars diverged
until the assignment plan's step 3.1: the library special-cased `-H-` as
deprotonation, where the validator reads it as a hydride removed and stores it
under the positive polarity. Since step 3.3b the string is the standard adduct
notation (the retired note's section 5, shipped as the assignment plan's step 3.3b), and both parsers, the validator and the frontend read it
through one notation module (`mascope_tools.composition.mechanism_notation`,
mirrored by the frontend's `src/lib/mechanism.js`) that also reads the legacy
spelling. The structured row below is still the fuller answer - it is what
multimers, neutral losses and multiple charges need - and it can build on the
string rather than replace a private dialect.

```
Adduct
  adduct_id
  operation        -- add | remove
  species          -- formula: H, Br, NO3, NH4, CH4N2O
  species_charge   -- int, may be +/-2
  multimer_n       -- default 1; enables [2M+H]+
  neutral_loss     -- optional; enables [M+H-H2O]+
  name             -- "protonation", "bromide adduct"
  -- derived: ion_polarity, ion_charge, mass_shift, display "[M+H]+",
  --          and the legacy spelling "+H+" (the map is exact)
```

Derived, not stored: ion polarity and charge. That removes the exact confusion
that caused the doc bugs - the user never types a sign whose meaning is
ambiguous.

*As built (MAS-318, the assignment plan's step 4.6).* Not a table of its own: the
columns sit on `ionization_mechanism` beside the string, which still decides - setting
it writes the row (`IonizationMechanism._write_row`), and alembic `c39f8f2c0b3b` filled
every stored row by reading its string, refusing to run on one that reads in neither
notation. The row is `mascope_tools.composition.mechanism_notation.AdductRow`, mapped
to and from the string by `to_row` and `from_row`; a species of several terms is held
as the legacy join (`(CH4N2O)H`), the electron as an empty species of charge -1, and
the two protons of `[M+2H]2+` as `(H)2` of charge +2, written back with a coefficient
that is always the ion's charge. A neutral loss is a removed term in a mechanism that
adds; the losses of a mechanism that removes fold into what it removes, as before.
Target ions are built for every shape; the composition finder and a run's channels
read only singly charged ions of one molecule with no neutral loss, so allowed charge
states stay +/-1 in the engine.

##### 4.5 `MethodBinding` - routing, decoupled from definition

How a file gets a setup. Resolution order:

1. explicit user assignment on the sample
2. **acquisition-method identity** (the new, correct key)
3. instrument + polarity, where unambiguous
4. filename pattern - the legacy token, demoted to a fallback

Polarity always comes from the file, never from the filename.

### Phase 3: the part contract (2-3 weeks, beside phase 8)

- **The composite cut:** section 4.5. A file whose polarity holds more
  than one MS1 stream is detected per stream and, where the streams are
  m/z ranges of one chemistry, stitched into one spectrum per polarity,
  behind the flag; every other file is byte-identical. **Being built**
  (decided 2026-10-05; a stitch rather than a split since 2026-10-06,
  decision 16). The flag stays off until all of it is in, so the cut
  delivers at its end, not step by step. In order - and these numbered
  items are what the pull requests, the hand-overs, #2098 and the plan
  page call **step 1** to **step 9**:
  1. **Step 1, the census.** ~~The census keys streams on the method's
     experiments (4.1)~~ - built
     in #2273: `scan_filters` reports each scan's segment and event from
     the scan index, and `mascope_thermo.streams` groups MS1 scans by
     signature, segment and event, the experiment closing the key only
     where a signature is shared. Each stream carries its identity beside
     its key, and the signature class reads only its signature key. A census,
     so it ships with no flag: `.props`, `mascope file scans` and the pooled
     note in a file's processing detail list the experiments, and peak
     detection pools them as before;
  2. **Step 2, the reader.** ~~The reader selects one stream's scans: a
     stream predicate beside polarity, time and MS order, answered by the
     same function the census keys its streams with~~ - built in #2278:
     every selecting method of both
     reader backends takes `stream`, and so do the public reads built on
     them (`get_signal`, `compute_sum_signal`, `get_tic_per_scan`,
     `get_scan_timestamps`, `get_peak_timeseries`, `get_centroids`,
     `get_centroids_per_scan`); the MS2 reads wait for phase 4. Nothing in
     processing passes one yet, and a selection that names none reads no
     key, so no file is read differently; the first scan is compared within
     its own stream;
  3. **Step 3, detection per stream.** ~~Per-stream peak detection, store
     labels and timeseries fill, behind the flag~~ - built in #2279:
     `backend.composite_scan_streams`, off by
     default, read by the file converter at a file's first conversion. The
     signal library's reads take a stream; the peaks of a file with more
     than one MS1 stream in a polarity are detected per stream and labelled
     in its store; its timeseries are filled over each peak's own stream; a
     rebuild goes by the decision recorded at the file's conversion and
     never rewrites it, and a store whose stream key the file no longer
     holds is stale, so rebuilt (4.3). With the flag on, every conversion
     of a raw Orbitrap file depends on the read of its streams, and a
     multi-stream file still gets one item per polarity: until steps 4 to 6
     that item reads the peak lists of every stream of its polarity
     together, an ion two of them measure counted twice; the file's status
     detail and the converter's census line still call its streams pooled -
     which is why the flag stays off;
  4. **Step 4, the stitch.** ~~The default map from the segments' ranges
     and microscans, the per-peak mask, the stitched sum signal and the
     overlap reading, recorded beside the store~~ - built in #2297, behind
     the same flag, as library work with no migration. `mascope_signal.stitch`
     draws the map of each polarity that holds more than one MS1 stream
     from the store's own streams, by the rule of 4.5: a segment claims its
     range trimmed by one per cent of the m/z at the lower edge and two at
     the upper, neither by more than a quarter of the range's width,
     rounded to whole m/z; where two claims meet, more
     microscans wins, and among equals the window whose lower edge is
     higher; an m/z no claim covers goes to the segment whose untrimmed
     range holds it, under the same tie-breaks; an m/z no range holds is
     nobody's. The detection that labels a store's streams writes with
     them the per-peak `composite` mask, the map (`stitch_map`) and what
     two segments read where both measure (`stitch_overlaps`), and
     `get_composite_sum_signal` reads a polarity's stitched sum signal by
     that map, each sample labelled with its `segment`. 4.5 says what
     building it settled and what was read back on real files. Its gates:
     every layout of the test set that runs more than one range stitches
     with nothing configured, a one-scan segment and a SIM window among
     them, on two files of each; a file not detected per stream carries
     nothing of the stitch, and the pooled stores of the regression corpus
     are what they were, array for array; a layout that names ranges a
     file does not hold is passed over with a note, and nothing hands one
     in until step 9. With it, a file whose polarities only run one
     experiment again is detected whole: `peak_streams` counts what a
     polarity's streams measured, and not the streams (4.5): their
     signature, microscans and AGC target as built, and since MAS-208
     their scan ranges and microscans, so that one range run at two
     resolutions is pooled too. What it leaves for the steps after
     it is in 4.5, and one of those is not theirs by the list below: a run
     that repeats beside another experiment is still a stream of its own
     to the detection and the stitch, which gives the composite the first
     run and leaves the others out, so the flag stays off for a file of
     that kind until the reader selects several streams as one and its
     repeats are one segment (#2098, decision 14);
  5. **Step 5, the composite row and its item.** ~~The stream table with
     the composite column, and one item per polarity pointing at its
     composite~~ - built in #2282 and #2283: `acquisition_stream` with
     `composite_stream_id` and `stitch`, and a nullable
     `sample_item.stream_id` (4.4); the rows written for every file from
     its census and its store when its items are created, a composite row
     per stitched polarity with the map on it, and each polarity's item
     pointing at its composite, else its one stream, else nothing (4.4).
     Nothing reads the pointer yet;
  6. **Step 6, the consumers** read the composite - built in #2307 for the
     peak list: the loader answers the composite's rows by default, so the
     peak listing, matching, the calibration, the exports and the by-m/z
     route take them, and the listing and the alignment average each row by
     its own stream's scans, and the sample spectrum and the match view's
     profile show the stitched sum signal, each stream's range over its own
     scans (`get_sample_sum_signal`), so a listed peak sits on the profile
     it was detected in. Assignment loading reads the composite through
     the same loader. Built in #2329, the readers left over: the item
     TIC over the scans of the polarity's streams where the store stitches
     it, and the per-scan export's TIC on the store's own axis (4.3, 4.4);
     the bulk create giving an item made by hand the row the pipeline's
     item of its file and polarity reads, without writing any (4.4) - and
     looking it up once more where the insert finds the row gone, the file
     having been processed again meanwhile; the
     sample spectrum route asking for the rebuild of a stale store it
     meets, as a match does (`request_stale_peak_store_rebuilds`), in the
     name of whoever opened it where that person may rematch the sample
     and their account may ask the file converter (an editor of the
     workspace whose global role is editor or above) -
     the request still fails for that sample, and says the detection is
     queued; and the route for several samples' spectra answering the
     samples it can, the stale ones empty in their place, listed under
     `stale` and named in `warnings`, which is what the SDK logs of an
     answer (both from the review of #2311). Built in #2330, the views:
     the sample spectrum returns its `segments` - the streams that own
     some m/z of the composite, each with a label read off its key and,
     where the file's stream row says, its scans and microscans - and the
     map's `runs` in m/z order on the file's own axis, each with the
     positions its samples take in the answered arrays; the peak listing
     returns each peak's `segment` and the same `segments`. Both are null
     for a sample whose store stitches nothing of its polarity, and the
     store decides it, as for every reader
     (`samples.lib.samples_segments`). The sum spectrum view draws one
     trace per run, so that no line joins two ranges across the step at a
     boundary, each segment in its own shade, with a dotted line where two
     runs meet. A run is drawn out to its bounds along the baseline - a
     stored profile has samples only around its peaks, and a run's line
     would otherwise stop at its last cluster, short of the boundary - so
     the line is missing only over m/z that no run owns; where a boundary
     cuts a peak nothing is added, and the two halves stand as two ranges
     measured them (`segments.js`, `signalStretches`). A peak's hover and a
     column of the peak table name its segment. Still open: a per-stream
     store a match meets stale being rebuilt and its rows written with the
     composite on the next processing (4.4);
  7. **Step 7, the fits per segment:** calibration and the instrument
     function per segment, each segment on its own anchors where it holds
     enough, the overlap shift and the unshifted borrow as fallbacks, the
     quality block per segment naming which (decision 5). ~~The m/z
     calibration~~ - built in #2332: the record carries a factor per
     stream beside the file's, every reader of one stream goes by it, an
     apply moves each stream's rows and signals by its own and keeps the
     store's axis in order, and the fit goes stream by stream with the two
     fallbacks (4.3, 4.5). ~~The calibration dialog and the sample's badge
     naming a segment that took its factor from a neighbour~~ - built in
     #2333: the dialog lists the sample's scan ranges above the calibrants,
     each with how it was calibrated and how far that moves it, and says
     which range each calibrant was found in; the badge of an applied fit
     names the ranges not fitted on calibrants of their own
     (`src/lib/calibrationSegments.js`). A range's `source` says how it
     came by its calibration and not why it has no fit: the texts quote
     the reason the fit recorded for the range and guess at none, since a
     range can hold calibrants that failed the fit, and can take a
     neighbour's calibration unchanged though the two share plenty of
     ions. The dialog fits at its own settings and the badge reads the
     record, so where the two read otherwise - the pipeline applies a fit
     at a wider m/z error tolerance after a warning - the dialog lists the
     ranges of both. A range below the quality bar (its issue names it
     under `segment`) says why on its own line and is named nowhere else
     in the dialog. ~~The detail naming a window no anchor falls in~~ -
     built in #2334, from the fit: a file matched on its calibration says
     which of its ranges have no fit of their own, with the reason
     recorded, and whose calibration each was given, across how many
     shared ions or as it is (`process.status.carried_calibration_note`).
     ~~Still open: the instrument function per segment~~ - built: each
     segment is fitted one of its own (4.3), and the detail states each
     range's resolution at m/z 200 (`process.status.stream_widths_note`);
  8. **Step 8, re-process.** ~~A re-process rebuilds a file's store under
     the current rule, so a site's composite batches can be
     re-processed~~ - built in #2328: a re-processing
     (`re_process_sample_files`) is the one run that decides again how a
     file's peaks are detected. It reads the setting as it is at that
     moment and detects the file's peaks under it before it makes the
     file's samples (`process/peaks.py`), once its run has bound the file
     (#2347): after the calibration is reset,
     so on the acquisition axis, as a first conversion detects them, and
     before the old samples are cleared, so that a file whose peaks cannot
     be detected keeps them. The decision is recorded as a conversion
     records it, and every rebuild after goes by it. Only where the answer
     can differ from the store the file has: a raw Orbitrap file whose
     record or whose store says per stream - its map is drawn by the rule
     of the day as well - or, with the setting on, whose own streams give
     more than one thing measured in a polarity. Every other file's store
     is left as it is, its peak ids included, and with the setting off a
     pooled file is not read for its streams at all. A file whose streams
     cannot be read is refused before anything of it is touched, since it
     cannot be told from one whose peaks have to be detected apart - and
     one whose record or store already says per stream is read for them
     as well, since its peaks are detected again either way and that takes
     the raw file. A detection writes its store beside the one the file has
     and puts it in its place once it is whole
     (`mascope_file.io.write_peaks`), so a write that fails part-way leaves
     the file its store, and the decision that store was built by is put
     back; a file with no store yet keeps the new decision, which its
     first store is built by. The calibration the reset cleared goes back
     on such a file too (`restore_mz_calibration`, from both records as
     the reset found them): the samples it keeps were matched on it, and
     without it their matches would sit off a store left on the
     acquisition axis. A restore that fails says so in the file's status
     and the run's report, and the next re-processing repairs it. A bind
     and a process-on-request keep going by the record: they rebuild files
     a person may have made a sample from, and that sample is defined
     against the store as it is. The backend reads the setting when it
     starts, as the converter does, so both are restarted after a change;
     Run as phase 8 on the two sites that acquire composites (2026-10-15
     and 16): batches of 25 through the service the route schedules, one
     batch at a time and paced against each site's own ingest; 7,312 and
     889 files at 2.5 to 3 s a file, every one done and stitched, nothing
     else disturbed. The counts are in the status table at the top and
     the operator's steps in `maintaining.md`, "The composite cut".
  9. **Step 9, the override and the drift:** the layout override in the
     catalogue entry and the recipe, and the overlap drift in the
     processing detail. ~~The overlap reading in the detail~~ - built in
     #2334: every status of a stitched file says, for each pair of ranges
     that share an ion, how far the second reads the ions from the first in
     ppm, as the instrument recorded them, and at how many times the
     intensity - the medians the store recorded at detection
     (`process.status.overlap_readings_note`). The detail names a stitched
     file's ranges by scan range, as the views do, where it printed each
     stream's whole key: four keys took a quarter of the detail's bound,
     and what is said of the ranges comes after them. A reading pairs two
     streams of one polarity, so a file stitched in both polarities names
     the polarity of each sentence of readings, which the ranges' names do
     not tell apart. The keys and the readings are read off the store's
     metadata in one read (`process.status.read_store_stitch`), as every
     registration and run of every file reads them. The detail's bound is
     2,000 characters: what a four-range layout can have to say comes to
     more than the 1,000 it had, and the readings, said last, were cut. It
     reports and judges nothing. Still open: a warning when a file's
     reading leaves what its layout usually reads, which needs the layout's
     history and a bound nobody has measured yet; and the layout override,
     which waits for a layout that needs one (decision 17).
- **The scope object.** A scan scope (stream, t0, t1), the stream a
  composite where the file holds one, replaces the bare polarity in:
  - reader selection;
  - peak detection and the store labels;
  - timeseries filling;
  - `extract_peaks` (defaults to the item's scope);
  - `compute_match_isotopes`;
  - peak-assignment peak loading;
  - `create_sample_items` (windowed TIC);
  - the exports.
- **Supporting changes:**
  - `acquisition_stream` with `composite_stream_id`, and
    `sample_item.stream_id`.
- **This absorbs** phase 1 of `multi_sample_items_per_file.md`.
- **Gates:**
  - demo goldens byte-identical;
  - two windowed items over one file give different, correct intensities;
  - one composite file of each chemistry yields one item per polarity
    whose peak list spans the file's whole range, each region from the
    segment that owns it under the site's own map, with the first reagent
    scan kept and the offset per segment and the overlap drift reported;
    the pooled store of the same file shows the loss the site measured;
  - the corpus file with eight experiments yields eight peak lists in its
    store and one item per polarity;
  - every layout of the test set stitches with nothing configured, a
    one-scan segment and a SIM window included, and a layout override is
    ignored with a note where a file's ranges differ from it.

### Phase 4: per-stream state (about 2 weeks)

- **Per-stream fits:** calibration and instrument function per segment,
  which the composite cut needs and builds (phase 3, step 7).
- **Items and batches:** the composite cut leaves one ACQUISITION item per
  polarity, as today; windows (phase 6) cut more. The batch name gains the
  signature class only where one binding yields more than one class on a
  day (section 8).
- **MSn:** streams attach to their parents; the MS2 routes take the stream.
- **Existing data:** nothing rebuilt; an explicit re-process stitches a
  file already ingested (4.5, 9.1).
- **Gates:**
  - a composite file's segments are each calibrated, its item carries all
    of them, and a re-process of a pooled file stitches it;
  - the polarity-switching corpus files get one calibrated item per
    polarity, their repeats as one segment;
  - the internal MS2 acquisitions keep their spectra;
  - the dual-polarity match loss of 2.1 does not reproduce.

### Phase 5: chemistry detection (audit built; the rung after a release in audit mode)

- **Deferred (decision 3)** behind phases 3, 4 and 8, as the catalogue and
  the one-click park cover the cold start; built as an audit ahead of phase
  8 all the same (MAS-92), since it binds nothing and needs nothing of the
  profiles but their reagent libraries. Its value is a reagent changed
  under an unchanged method, and the suggestion on a parked file.
- **Dependency:** the epic's reagent libraries, on `develop` since the
  assignment plan's stage 3 merged.
- **Built (MAS-92, #2649):** the scorer with its four guards
  (`mascope_tools.composition.chemistry_detection`), run on every bound or
  parked file, and its evidence stored beside the rung
  (`sample_file.binding_evidence`, `backend.chemistry_detection`). Measured
  on the labelled corpus: 92 calls, none wrong, 53% no call (5.4).
- **Remaining:**
  - a release in audit mode, and a production shadow read per site over
    the stored evidence (MAS-501): read on 2026-11-03, it fails at site A
    (2.0%) and holds at site D, the other sites too thin (5.4);
  - version 3 holds nitrate off ambient-ion spectra on a TOF with a
    signal floor (#2846, MAS-639); version 2 (MAS-640) widened the anchor
    window of a TOF and of an unknown class. Neither is read on production
    yet; version 4 (MAS-1244, #2968) caps the anchors' spread at the claim
    window, which the MAS-707 read found changes no call;
  - the rung: a provisional binding where no higher rung binds and the score
    reaches 0.4, with its review item (5.5) (MAS-502, blocked by MAS-501).
- **Gates:**
  - confusion on the labelled corpus, and a production shadow read per site;
  - rung 5 switched on only at or below 1% wrong calls.
- **Ownership:** this takes over the routing half of assignment quality plan
  step 3.5.

### Phase 6: recipes and windows (3-4 weeks)

- **Rules and sources:** the recipe table, the rules of 6.1, the trace
  sources of 6.2 (the external CSV waits for phase 7), and cached traces.
- **Endpoints and UI:** preview and apply, the Raw files chromatogram, and
  bulk re-split.
- **Epochs:** detected epochs, once phase 5 is on.
- **Time:** a window's sample is placed by its start (6.4, MAS-109);
  `sample_view` and `mascope_viz`'s scope follow.
- **Gates:**
  - the exposure experiment of 2.5 splits into its five blocks;
  - long TOF files split into aligned windows within the item ceiling;
  - a polarity pooled from streams on one range at one microscan count
    (4.1) - repeats, or a resolution changed part way through, as in the
    targeted file of #2422 - is cut at its streams' boundaries in time by
    the `blocks` and `gaps` rules, one item per block sharing the pooled
    peaks (MAS-249). Whether a resolution change also deserves a detection
    and an instrument fit of its own waits for a file where it matters;
  - the batch views stay responsive at the resulting sample counts.

### Phase 7: declarations and the long tail (open)

- **Rung 0 and declared epochs:**
  - an agent-uploaded sidecar, aligned by the existing CSV aligner.
    Its first form is a record of the whole file, not of epochs within
    it: the control program names the file's chemistry and the step
    that acquired it in a JSON document beside the file. That is built
    ([acquisition_sidecar.md](acquisition_sidecar.md)): the server keeps
    the record on the file and binds the file by the mode whose token
    it names, ahead of the file's name. Epochs declared within a file,
    and the channel readings to align them by, are not;
  - a control program paired as its own device and posting journal events;
  - an analog-input mapping for sites that wire one.
- **MS2-only parts (#2068).** First cut built (4.2): a file with no MS1
  scans is stored and, where nothing binds it, filed as an MS2 part, one item
  per polarity. Remaining: an item per (precursor, activation) stream if
  decision 6 goes that way, a fragment peak list per MS2 stream, and the
  browser's side. A sample with no MS1 scans opens there with an empty
  spectrum and no peaks, and nothing yet shows its fragmentation scans or
  says that they exist; they are read with the SDK.
- **Centroid-only scans (#1241).** Built: scans that stored their
  centroids alone (`c` in the filter, 4.1) have no profile to average. Their
  summed signal is their centroids, averaged as the peaks are and drawn as
  sticks, and it says so, so the instrument-function fit reads no peak shape
  off a stick: the resolution function is read off the resolution each
  scan's centroids report, the strong ones where there are enough and never
  a merged or side-lobe centroid, and the peak shape is a Gaussian. Their
  peaks are the instrument's centroids, as every Orbitrap file's already
  were. A selection that mixes profile and centroid scans is summed as a
  profile, as before; the corpus holds no such file. A file converted before
  stays the blank measurement it was filed as (9.1).
- **Adduct-pair evidence** for methods without reagent ions in range.
- **Manual acquisitions.** A file started with no method loaded records no
  scan event - 14 of the corpus's 182 - and a setting changed by hand part
  way through leaves no mark. Such a file keeps the filter as its key (4.1).
  Splitting it where a declared setting changes is possible, since the
  microscan count and the AGC target never vary within a recorded event, and
  is not a priority: methods first (decided 2026-10-05). What does not wait
  is its fragmentation: a manual MS2 acquisition records no master scan
  either, names no method for a binding to be learned from, and puts its
  fragment scans after its MS1 block, and 4.2 says what each of those costs
  and how it is read.
- **Items per segment.** A site that wants each range of a composite as
  its own item and batch, which the composite cut does not make, would get
  it from a recipe setting; the census, the store and the stream rows are
  the same either way. Not asked for (2026-10-06).

### Order and parallelism

```mermaid
graph LR
    P0[0 foundations] --> P1[1 state + review]
    P0 --> P3[3 part contract, composite cut]
    P1 --> P2[2 method bindings]
    P2 --> P8[8 profiles + standard methods]
    P2 -.one migration at a time.-> P3
    P3 --> P4[4 per-stream state]
    P8 --> P5[5 detection, audit built]
    P4 --> P5
    E[reagent libraries, on develop] --> P5
    P3 --> P6[6 recipes + windows]
    P5 -.epochs.-> P6
    P6 --> P7[7 declarations]
```

After phase 2's rung there are two tracks: phases 3-4 (streams, first for
multi-range files) and phase 8 (the profiles and the standard methods).
**The composite cut leads** (decided 2026-10-05; a stitch since
2026-10-06). One site already acquires several ranges in one file; the cut
needs nothing from phase 8, since a composite file binds as a file does
today, once per polarity, and its item inherits that; and what remains of
phase 2 is operations work gated
on a release. Phase 8 follows the cut, or runs beside it when there are
hands for both. Phase 5 is deferred until both are in, and then ships as
an audit.
The two tracks touch different layers - seeding, calibration anchors and the
browser on one side; the reader, the store and matching on the other - and
meet only at `sample_item`, where each adds a column: one migration per PR,
sequenced, never opened side by side.

### How it lands

The work lands straight on `develop`, one small pull request at a time. There
is no epic branch.

**Why no epic.**
- Much of the work is fixes production needs as soon as they exist.
- Ingest runs on every upload at every site. What makes a routing change safe
  is a flag and a measurement on real traffic. A shadow mode only measures
  anything once it ships in a release.

**Rules for each pull request:**
- **Byte-identical single-stream files.** It keeps them unchanged, and the demo
  bundle goldens pin that.
- **Reproducibility run.** One that can move pipeline output (reading, peak
  detection, calibration, matching) is also dispatched through
  `reproducibility.yaml` before it merges.
- **Behaviour changes ship inert.** Each arrives behind a `[backend]` flag, in
  both copies of the runtime toml, and starts in a shadow or check-only mode:
  - **phase 2:** method bindings are learned and compared with the token first;
    routing on them is switched on per site afterwards;
  - **phases 3-4:** the multi-stream work sits behind one flag from the
    first cut on, `backend.composite_scan_streams`, off by default until the
    cut is complete;
  - **phase 5:** detection runs check-only for a release before it may bind
    anything (`backend.chemistry_detection = "audit"`, the default).

  Phases 6 and 8 need no flag: the default recipe splits nothing, a
  profile's seeded rows are inert until a file is bound to one, and naming
  batches after the profile applies to new batches only.
- **One migration at most** per pull request.
- **Status kept current.** It updates the status table at the top of this note
  and ticks its item on #2098.

**Coordination with `epic/assignment-quality`.**
- Phase 3 changes how peak assignment loads peaks, in the service that epic
  rewrote. So the reader, store and matching layers land first, and the
  assignment consumer follows after the epic merges.
- Phase 5 builds on that epic's reagent cluster libraries, which are on
  `develop` since the assignment plan's stage 3 merged; it is deferred behind
  phases 3, 4 and 8 (decision 3).

**The one exception.** If the stream work of phases 3-4 cannot be cut into
steps that each keep single-stream files byte-identical, that part alone goes
through a short-lived stacked branch, merged as one unit.

---

## 11. Validation

- **Demo bundle goldens:** byte-identical through every phase. Single-stream
  files must not notice any of this.
- **Fleet regression corpus:**
  - the re-baselined manifest (routing per file);
  - the two polarity-switching files (streams);
  - one composite file of each chemistry from the site that runs them
    (segments, the stitch map, the first-scan rule): a test set of about
    2,600 files, 2 GB, covering every one of the 21 layouts the site ran
    between 2026-10-04 and 06 - all its composite files, the two-segment
    trials, the settle-then-measure files and the old pairs around its
    own comparison - sits on the internal test box since 2026-10-06, with
    a manifest line per file, and one file of each chemistry is in the
    corpus. Read off it so far: the default map of every composite layout
    (4.5, 2026-10-07), the shared ions and the window factor of every
    overlap and their stability over a night (4.5), the first-scan
    rule, which drops no opening scan of any stream of any layout when
    compared within the stream (4.3), and the stitch itself, end to end
    on two files of each layout that runs more than one experiment (4.5);
  - the labelled streams (detection confusion; measured per file polarity
    on 2026-10-26, 5.4);
  - the exposure file (trace windows).
  The corpus is internal. Anything committed as a fixture must be synthetic
  or published.
- **Hermetic tests:**
  - a fake reader with scripted filters and traces for selection, blocks,
    epochs and every guard, one test per gate so that each decision is
    pinned;
  - a mutation pass over the guards.
- **Production shadow:** detection in audit mode for a release, with the
  disagreement rate per site read before rung 5 is enabled.
- **A fresh install:** phase 8's first-file gate, run against a database that
  holds nothing but the catalogue.
- **A shareable composite and MS2 acquisition** is needed for committed
  fixtures. The corpus files cannot be used; a standard method of 5.3 run on
  the internal instrument is the way to make one. Until there is one, the
  MS2 tests that need no site file read a committed MS1 file as a
  fragmentation acquisition, relabelling its scans at the OpenTFRaw
  backend's seam (`test_manual_ms2_acquisition.py`, `test_tic_scan_type.py`,
  `test_ms2_only_acquisition.py`): faithful for scan selection, the window
  and the census, and no substitute for real fragment spectra.

---

## 12. Decisions needed

1. **Binding target now.** ~~Seeded system-owned modes (recommended), or wait
   for versioned profile rows (plan step 3.5).~~ **Decided 2026-09-24:**
   seeded system-owned modes, shipped as eleven chemistries.
2. **Ladder order.** ~~The method binding above the token (recommended, on
   2.4), and the instrument default below the token.~~ **Decided 2026-09-24:**
   as recommended, with the two rules 2.4 and 5.3 now carry - a key routes
   only while its history agrees on one chemistry, and a constant method name
   counts as none. Without them the order is unsafe on TOF, where one constant
   key covers 82% of files. **Revised 2026-09-30** on the first fleet
   measurement (5.7): a *learned* binding sits below the token, as rung 4,
   and a *confirmed* one above it, as rung 2. The two rules stand.
3. **Detection authority.**
   - Audit-only for a release, then provisional above a measured precision
     gate (recommended).
   - Never final without a person.
   **Decided 2026-10-01:** deferred. The standard-method catalogue and the
   one-click park cover the cold start, so detection follows phases 3, 4 and
   8 and ships audit-only first, as recommended; never final without a
   person. **Built as an audit on 2026-10-26** (MAS-92, 5.4); its binding
   threshold is set there.
4. **Default stream key.** ~~The full signature including resolution
   (recommended), or polarity plus scan range only.~~ **Decided 2026-09-24:**
   the full signature, resolution included, though resolution is not expected
   to vary within a file. **Revised 2026-10-05** by decision 14: a stream is
   one experiment. The signature describes it and decides its batch, and
   the key gains the event number only where one filter carries more than
   one.
5. **Calibration scope.** ~~Per stream (recommended; required for different
   chemistries in one file).~~ **Decided 2026-10-01:** per stream, and
   required already by the first cut of 4.5, where two ranges of one
   chemistry calibrate in one file. **And the instrument function, decided
   2026-10-02:** per stream always, not only where streams differ in analyzer
   or resolution (4.3); a stream too thin to fit borrows a sibling's fit.
   **And a stream that cannot be calibrated, decided 2026-10-05:** it fails
   visibly and borrows nothing, because two ranges of one file trap
   different ion populations (4.5). Both items of a split file calibrate
   against the one collection their binding carries, counted per stream.
   **Revised 2026-10-06** for the composite cut (4.5): a segment too short
   of anchors takes the fit of the nearest segment in m/z of its polarity
   and says so, rather than failing. The site's measurement puts the offset
   between segments at about a ppm, which bounds the cost of borrowing
   where an uncalibrated segment's error is not bounded; and the analyte
   windows exclude the reagent ions by design, so their anchors are
   analyte ions the collection must carry. **Proposed the same day,** on
   the user's point that a segment need not hold any known anchor: the
   overlaps carry the calibration across - a segment short of anchors takes
   its neighbour's factor shifted by the offset the ions both measure in
   their overlap show, chained from the reagent scan outward, and only a
   segment with no usable overlap borrows unshifted (4.5). **Decided
   2026-10-06:** each segment on its own anchors whenever it holds enough -
   a ppm is a large error - and the overlap shift, then the unshifted
   borrow, only as fallbacks, each named in the quality block; the
   collections are to carry anchors that reach every window of a layout
   (4.5). **Read off the test set 2026-10-07:** in the site's layouts the
   overlaps that carry anything are reagent-to-low (25 ions nitrate, 11
   uronium) and mid-to-high (29 nitrate, 3 uronium); nothing reaches the
   mid window from the reagent scan, so the mid window - where the
   analytes are - calibrates on its own anchors or borrows unshifted, and
   the collections must carry anchors inside it (4.5).
6. **MS2.** Attach to the parent item by default (recommended), or separate
   MS2 items. **Partly settled 2026-10-05** by the first cut of the MS2
   parts (4.2): attached where the parent has an item, and one part per
   polarity for a file with no MS1 scans that nothing binds. Open:
   whether a part is cut finer, into an item per (precursor, activation)
   stream, which is what would make a stepped-energy acquisition a batch of
   its steps.
7. **Batch naming.** ~~Add the signature class only when needed
   (recommended), or always.~~ **Decided 2026-10-05:** only when needed, and
   computed. Items join a batch by what their experiment measured - the
   filter's fields, the resolution, the microscan count and the AGC target -
   and the name shows only what differs among the kinds one binding yields
   on a day, which keeps a site's two ranges in the two batches it has
   today (4.5). **Revised 2026-10-06:** a composite file's one item per
   polarity joins the batch its binding and day give, as today; grouping
   by what was measured applies to nothing the composite cut makes, and is
   withdrawn with the split.
8. **Recipe scope.** Per instrument with a site default (recommended), or
   per workspace.
9. **Token fate.** ~~Keep it as a supported rung and learning source
   indefinitely (recommended), or drop the browser-side requirement once
   phase 1 lands.~~ **Decided 2026-09-24:** keep it indefinitely. The two
   rules in 5.3 lean on it - a key that is ambiguous or constant falls back
   to the token, so it stays the floor the ladder rests on.
10. **Long-file windows.** Aligned to acquisition start or to UTC boundaries.
    UTC boundaries line up across instruments.
11. **First declaration channel.** ~~An agent sidecar (cheapest; the aligner
    exists), control-program pairing, or analog-input wiring.~~ **Decided
    2026-10-06:** an agent sidecar, and first as a record of the whole
    file rather than of epochs within it: the control program writes a JSON
    document beside each file, the File Agent sends it with the upload, and
    the file is bound by the chemistry it names
    ([acquisition_sidecar.md](acquisition_sidecar.md)). Control-program
    pairing and analog-input wiring stay open.
12. **What a binding learns from, and whether it may change its mind.**
    Raised by 5.7, and it gates the per-site switch. The design so far reads
    a method's whole history and fixes a binding on the first answer. The
    measurement argues for the opposite emphasis: what a method runs *now* is
    what a future file should route by, and a model that has been changing -
    new mode rows standing in for edits that were not possible - makes distant
    history an unreliable teacher. Three moves, the first two complementary:
    (a) empty `method_binding` and let live learning refill it, which costs
    nothing today because the table is `shadow` everywhere and has no readers,
    and leaves it holding current practice only; (b) let a consistent run of
    newer observations re-point a binding, keeping `ambiguous` for genuine
    concurrent conflict rather than for drift across years; (c) bound what the
    backfill folds to a recent window, or drop the backfill. Recommended: (a)
    now, (b) before rung 2 routes anything, and (c) decided along with (b),
    since a backfill that seeds from a window is nearly the same mechanism.
    Whichever is chosen, **already-bound samples are not re-bound**: the
    ladder applies to files arriving after it is switched on, so the
    historical rows never have to be reconciled.
    **Decided 2026-09-30:** a fourth move the list lacked, (d) - a learned
    binding routes only where no token binds, so the disagreement the
    measurement found cannot re-route a file - together with (b) in its
    simplest form, the row of the newest three agreeing observations. Not
    (a): the history is what lets an explicitly re-processed parked file
    route. (c) is moot once the backfill leaves the newest row. Section 9.1
    carries the rules for files already processed.
13. **Standard methods as a routing source.** **Decided 2026-10-01:** shipped
    beside the profiles with a catalogue, consulted in rung 4 when an
    instrument has no binding for the key yet, keyed on the method text's
    hash with the name as the fallback (5.3). Settled inside it: an edited
    copy that keeps a shipped name parks once rather than routing by name;
    a changed signature class is noted, not refused; shipped TOF
    configurations are named per chemistry.
14. **What a stream is.** Raised by a production method read on 2026-10-05
    (4.1), whose two experiments differ in microscans and AGC target and in
    nothing the filter shows. ~~Each scan event its own stream wherever one
    filter carries more than one (recommended); or promote the settings
    that differ into the signature; or leave such files pooled.~~ **Decided
    2026-10-05:** one experiment, one stream, whatever sets the experiments
    apart, and one item per repeat of an identical experiment. A file that
    records no scan event falls back to the filter. There are no grouping
    parameters to choose, at a site or in a recipe. **Revised
    2026-10-06:** the census keeps one stream per event, repeats included;
    the items do not follow it one to one. Streams of one signature and
    the same settings are one segment of their composite, and a composite
    file gets one item per polarity (4.5). One item per repeat is
    withdrawn; a cut by time is a window's (section 6). **Built in part
    with step 4** (#2297, decided in its review on 2026-10-07): a polarity
    whose streams are all one such group is detected whole, so its repeats
    are averaged together as this decision says. The group is told by
    signature, microscan count and AGC target; by signature alone the
    settle-then-measure method this decision was raised by would count as
    a repeat and be pooled again. **Revised 2026-10-22** (MAS-249, built in
    MAS-208): the group is told by scan ranges and microscan count, which
    are all the stitch ranks streams by, so streams that tie in it are one
    group whatever else sets them apart - a resolution changed part way
    through (#2422), a scan mode, an AGC target - and whether or not they
    interleave in time, which no composite in reach does. The microscans
    still keep settle-then-measure two things. Pooled, not split: a cut in
    time is phase 6's, by the `blocks` and `gaps` rules (section 10).
    **Not built:** a group beside another
    experiment of its polarity, where the detection and the stitch still
    take each stream on its own and the composite is the first of them
    (4.5). Reading such a group as one segment needs the reader to select
    several streams as one, and is marked on #2098.
15. **What is built after phase 2.** **Decided 2026-10-05:** the stream
    first cut (4.5), ahead of phase 8, which follows it or runs beside it.
    **Revised 2026-10-06:** the composite cut, in the same place.
16. **Stitch, not split.** Raised 2026-10-06 by a site's composite method
    (4.5): several ranges of one chemistry in one file, each measured so
    that it fills the trap on its own. ~~One item per range, as the first
    cut was first written; or one spectrum per polarity stitched from the
    ranges.~~ **Decided 2026-10-06:** one spectrum per polarity, stitched,
    and one item, as a file gets today. The per-range split of the earlier
    text is withdrawn; what it had built up to the store is the
    composite's foundation.
17. **The stitch map.** Computed by default from what the file carries -
    each segment's range trimmed inside its edges, the segment with more
    microscans owning an m/z two claim, the higher window among equals -
    or fixed per layout by the catalogue entry or the recipe; or both, the
    layout overriding the default (recommended). Fitted to one site's
    layout and checked 2026-10-07 on the twelve composite layouts of its
    test set, every one of which it maps without configuration (4.5), so
    the default stands on its own and the override is for edges a default
    cannot know, such as where a reagent ion must stay out (4.5). Measured
    2026-10-06: the reader's
    intensities are per unit of injection time (4.5), so segments compare
    as they are, up to the layout's own window-to-window factor, which the
    overlap reports. **Built 2026-10-07** (#2297) as the default, with the
    place a layout enters. Building it settled three things the rule does
    not say, each open to this decision: an edge is read at the four
    decimals its key states, a trimmed edge on a half goes to the even
    m/z, and two streams the rule cannot tell apart go by their order in
    the file (4.5). **Decided 2026-10-07, in the review of #2297:** neither
    trim takes more than a quarter of the window's width, so every window
    claims at least its middle half, and a narrow window that lies inside
    a wider one of the same microscans owns it by the tie-breaks as they
    are, since it starts higher. A narrow scan is the accurate one, and
    without the cap a window narrower than three per cent of its m/z
    claimed nothing and lost its region to whatever wider window lay over
    it. The tie-breaks stay: the narrower window winning outright would
    move the boundary the site drew between its mid and its high window.
    **Decided 2026-10-10: the computed rule stands as the default, and the
    map rule does not change.** A layout's own map, in the catalogue entry
    or the recipe, stays the place for what the rule cannot know, and is
    built when a layout needs one. Whether more microscans should decide
    an overlap had been left to be read off a site's files, on the worry
    that the rule hands an overlap to a window that runs a single scan.
    Read on the internal test box over 507 stitched polarities of one
    site's files, twelve layouts acquired over six days: in every overlap
    of every layout, the window the rule picks holds more kept peaks there
    than the one it passes over. The low or narrow window holds 126 to 158
    where the reagent scan beside it holds 11 to 36; a window run once at
    ten microscans holds about 130 where five reagent scans at one
    microscan hold 27 to 44; the mid and the high window, which tie on
    microscans, 32 to 36 against 38 to 41 over m/z 444 to 451.
    - **The ammonia channel is the case the rule was questioned on, and it
      is read as the method means it.** In the uronium layouts m/z 78.065
      is taken from the narrow window in 88 of 88 files, at 1,400 to 2,200
      a scan and a signal-to-noise of 50 to 71, where the reagent scan
      reads 19,000 to 22,000 at 24 to 26: the reagent dimer's fragment on
      the same m/z (4.5), which the narrow window exists to keep out. So
      the channel steps down some nine to fourteen times between a pooled
      file and a stitched one of the same method, and that step is the
      measurement becoming the one the method was designed for.
    - **One ownership is left as the rule draws it, and is the site's to
      change.** The newest uronium layout adds a SIM window over m/z 40 to
      75 at ten microscans, which takes the bottom of the range from the
      reagent scan: 20 peaks there against 12, the reagent scan reading the
      ions both hold at 1.9 times the window's. If the reagent ions are
      meant to be read from the reagent scan, that layout is the first to
      need a map of its own.
    - **The report stays for the next layout.** `db script run
      report_stitch_overlaps` (#2331) reads the same records per layout on
      any server: who owns each overlap, how the second range reads the
      ions both hold against the first, how many peaks each holds there
      that the other does not, and the ions most of the files list as far
      off the layout's ratio. It writes nothing and decides nothing. How an
      operator runs it: [maintaining.md](../maintaining.md#method-bindings).
    No map of the test set moves, so "every layout of the test set maps
    with nothing configured" holds as it did (4.5).

18. **The quality badge of a stitched file.** Raised 2026-10-14 by a look at
    #2333 on a stitched sample: with each fitted stream judged on its own
    block, a one-calibrant range whose correction exceeded the lone-point
    cap turned a file that had shown only the drift badge into a warning.
    **Decided 2026-10-14 (MAS-87):** the badge stays as it is. The verdict
    reads the worst fitted stream, so a stream anchored to a wrong peak
    keeps the file below the bar and, under `enforce`, out of matching;
    drift is read once, from the pooled pre-fit error, since it is the
    instrument's condition and not a range's. The false warning is closed
    by the vouching rule of section 4 (#2345): a stream fitted on too few
    calibrants to vouch for its own correction is vouched for by another
    of the file within `STREAM_CORROBORATION_PPM`. Not taken: a pooled-only
    verdict, which would let a wrong-peak stream through; per-stream
    badges, which need storage and a migration for a row that has one
    badge. Files calibrated before #2345 keep their stored verdict until
    re-processed under phase 8. Revisited only if per-stream drift becomes
    real (Q Exactive band steps), which is the axis-fingerprint work in
    the calibration node, not the badge.

19. **The composite default.** Raised 2026-10-14 (MAS-91): the cut shipped
    behind `composite_scan_streams`, off, while one site ran it as the
    canary. ~~Flip it in a minor release once the canary has run clean
    through phase 8 and the corpus is re-baselined, or hold it for 2.0;
    re-process the other sites' older files in the same campaign, or leave
    them pooled until asked.~~ **Decided 2026-10-20 (MAS-91):** on by
    default from the next minor release, 1.14.0, once phase 8 had run on
    the canary and the corpus had been re-baselined under the cut (MAS-89).
    The two sites that acquire composites already run it with their older
    files re-processed, so the flip changes what any other site produces
    only for the multi-range files it acquires from then on; a site that
    holds pooled ones re-processes them by the runbook in
    [maintaining.md](../maintaining.md#the-composite-cut), and a site that
    must keep pooling sets the setting false in its env toml.

---

## 13. Relationship to earlier designs

| Design | What happens to it here |
|---|---|
| #749 chunk model (one `sample_file` per part) | Not adopted (3.4). Parts are streams and items. |
| `multi_sample_items_per_file.md` | Its phase 1 is phase 3 here. Its segment API and chromatogram UI are phase 6. m/z-range splitting is covered by streams, because the scan range is in the signature. |
| `ionization_method_config.md` (retired 2026-10-22) | Its Phase 0 items 3 (`method_file`, #2155) and 4 (the delete fan-out, #2156) are done. Its routing order (4.5) is revised by 2.4 and 5.7: a confirmed method identity above the token, a learned one below it, and no instrument-plus-polarity default. `acquisition_stream` and `method_binding` are the first concrete pieces of its `AcquisitionMethod` and `MethodBinding`. Its target model (section 4: `Instrument`, `AcquisitionMethod`, `IonizationSetup`, `Adduct`, `MethodBinding`) is carried into phase 8 here; its section 5 notation shipped as the assignment plan's step 3.3b; its section 7 was superseded by `fair_roadmap.md`; of its Phase 1, `Instrument` and `IonizationSetup` are built (MAS-300, after the Decisions MAS-350 and MAS-351), and so is `Adduct` (MAS-318). |
| `chemistry_profiles.md` and assignment quality plan step 3.5 | The profiles and their future rows stay there; the seeded profile of 5.1 is the interim form of its `reagent_profile` row, and `system_key` is the identity that migrates. Routing by detection moves here (phase 5), with the guards 2.3 shows it needs. |
| Setup-simplification proposal (2026-09-03) | Its steps 1, 2 and 4 shipped (#2044, #2046, #2070). Step 3 (presets) shipped half in phase 2 - mechanisms and modes - and completes in phase 8 with the collections; step 5 (instrument-scoped modes) is phase 2; steps 6 and 7 (notifications, per-file status) are phase 1; step 8 (the profile's reagent ions as calibration anchors) is phase 8, its further tiers later; step 9 (detection with review) is split between phases 1 and 5. Its routing ladder gains the method rung and loses the implicit instrument-plus-polarity rule. Its "profiles as shipped data" is section 5.1 here. |

---

## 14. Where it lands in the code

Function names are the stable reference; line numbers drift.

| Seam | Path | Phase |
|---|---|---|
| Method identity (shipped, #2155) | `libraries/thermo/src/mascope_thermo/processor.py` `RawProcessor.method_file`; `backend.py` `ReaderBackend.method_file`; `db/scripts/populate_orbitrap_method_file.py` | 0 |
| Filter parsing, stream census, per-stream parameter sampling | `libraries/thermo/src/mascope_thermo/backend.py` (`acquisition_parameters`, `_sample_evenly`, a new signature accessor); `server/backend/src/mascope_backend/file_converter/schema.py` `SampleFileProps` | 0 |
| Scan selection and stream identity | `backend.py` `scan_filters` (the scan event from the scan index, `_method_scan_event`), `OpenTFRawBackend._selected` and `_all_scans`; `thermo.py` `ScanSelector`; `backend.py` `_method_experiment` (segment and event, as the method counts them); `streams.py` `_keyed_scans` (which stream a scan belongs to), `scan_stream_keys` (what selection compares) and `_census`; `scan_filter.py` `ScanFilter.stream_key`; `method_keys.py` `signature_class` (built from signature keys) | 3 |
| Detection and store layout | `libraries/signal/src/mascope_signal/peak.py` (`OrbiPeakDetector._peak_streams`, `_extract_peaks_per_stream`, `_scan_axis`, `_strictly_increasing`, `record_decision`, `_allocate_peak_timeseries`); `libraries/thermo/src/mascope_thermo/streams.py` `peak_streams`, and `measured`, what it counts in a polarity; `file_converter/base_processor.py` `composites_scan_streams` | 3 |
| Timeseries fill, stale-axis check, acquisition window | `libraries/signal/src/mascope_signal/compute.py` (`load_peak_timeseries`, `_stream_timeseries_update`, `_read_stream_back`, `peak_store_streams`, `check_peak_store`, `check_stored_scan_axis`, `get_acquisition_window`) | 3 |
| The stitch | `libraries/signal/src/mascope_signal/stitch.py` (`stitch_map`, `composite_mask`, `owners`, `overlap_readings`); `peak.py` `OrbiPeakDetector._stitch`; `compute.py` (`get_composite_sum_signal`, `peak_store_stitch_map`); `libraries/thermo/src/mascope_thermo/streams.py` `microscans` (the count the map reads) | 3 |
| Peak listing | `server/backend/src/mascope_backend/api/controllers/samples/lib/samples_peaks.py` `extract_peaks` | 3 |
| Matching | `libraries/match/src/mascope_match/compute/isotopes.py` `compute_match_isotopes`; `api/controllers/match/lib/match_compute.py` | 3 |
| Assignment peak loading | `api/new/peak_assignments/service.py` | 3 |
| Item creation | `api/controllers/sample/items/sample_items_controller.py` `create_sample_items` | 3 |
| Instrument function | `libraries/signal/src/mascope_signal/instrument_func/fit.py` (`fit_instrument_functions`, on the stream's summed signal); `instrument_func/streams.py` (a stream's fit, kept in the peak store, and the reader by stream); `api/new/instrument_configs/lib.py` (`read_instrument_functions` by polarity or stream). `db/models.py` `InstrumentFunction` keeps the file's fit; its identity did not need the stream key (4.3) | 3, 4 |
| Calibration | `api/controllers/calibration/lib/calibration_mz_fit.py` (`_apply_sync`, `_apply_per_stream`, `_fit_per_stream`, `_resolve_calibration_isotopes`); `calibration_controller.py` `calibration_mz_apply`; `libraries/signal/src/mascope_signal/mz_factor.py` (the factor of a stream, and carrying one to a stream with no calibrant) | 0 (ordering, shipped in #2153), 3 (per segment, #2332), 4 |
| Pipeline and routing | `api/controllers/sample/files/process/service.py` (`_auto_process_sample_file`, `create_acquisition_batches_and_items`, `calibrate_with_retry`); `api/new/ionization/modes/util.py` (`resolve_ionization_modes_by_tokens`, `resolve_ionization_modes_by_peaks`) | 0, 1, 2, 5 |
| Provenance on items | `create_acquisition_batches_and_items` above; `db/models.py` `SampleItem` | 2 |
| Binding learner, backfill and report | `api/controllers/sample/files/process/bindings.py` (`_observe`, `resolve_modes_by_method_binding`); `db/scripts/backfill_method_bindings.py` (`_fold`, `_merge`); `db/scripts/report_method_binding_disagreements.py`; `mascope_backend/method_keys.py` | 2 |
| Profile seeding | `db/admin/ionization/ensure_system_modes.py`; `mascope_backend/ionization_catalogue.py` | 2, 8 |
| Standard-method catalogue | `mascope_backend/method_catalogue.py` (new), beside the ionization catalogue; consulted from `process/bindings.py`; the method text through `ReaderBackend` (the retired ionization note's 6.1) | 8 |
| Calibration anchors | `api/controllers/calibration/lib/calibration_mz_fit.py` `_resolve_calibration_isotopes` | 8 |
| Chemistry surface | `server/frontend/src/lib/panes/PaneIonizationMode.vue`, `lib/dialogs/DialogChooseChemistry.vue`, `stores/data/modules/ionization/mode.js` | 8 |
| Daily batches | `api/controllers/sample/batches/sample_batches_controller.py` `get_or_create_acquisition_batch` | 4 |
| MS2 | `api/new/ms2/` | 4 |
| MS2 parts | `api/controllers/sample/files/process/ms2_parts.py` (`ms2_batch_name`, `file_fragmentation_scans`); `process/census.py` (`fragmentation_polarities`, `holds_only_fragmentation_scans`); `process/service.py` `_file_without_chemistry`, `modes_to_rebind`; `file_converter/base_processor.py` `_process_without_survey_scans`; `libraries/thermo/src/mascope_thermo/processor.py` `RawProcessor._records_survey_scans`; `api/controllers/sample/items/sample_items_controller.py` `_sample_item_tic`; `libraries/signal/src/mascope_signal/peak.py` `write_empty_peak_timeseries` | 7 |
| Notifications | `socket/notifications/service.py`; the background-task decorator in `api/lib/api_features.py` | 0, 1 |
| Models | `db/models.py` (`SampleFile`, `SampleItem`, `IonizationMode`); new `AcquisitionStream`, `MethodBinding`, `IngestRecipe`, `Notification` | 1-6 |
| Reagent libraries (on `develop`) | `libraries/tools/src/mascope_tools/composition/reagents.py` (`REAGENT_CLUSTERS`, `match_reagent_clusters`, `detect_channels`); `profiles.py` | 5, 8 |
| Chemistry detection (audit) | `libraries/tools/src/mascope_tools/composition/chemistry_detection.py` (`detect_chemistry`, `fingerprint`, `DetectionRules`); `api/controllers/sample/files/process/detection.py` (`record_chemistry_detection`), called from `process/service.py` once a file is bound and from `_park_needing_chemistry`; `db/models.py` `SampleFile.binding_evidence` | 5 |
| Changepoints | `libraries/tools/src/mascope_tools/stats/peak.py` (ruptures) | 6 |
| External traces | `libraries/signal/src/mascope_signal/kecu.py` `csv_to_xarr` | 7 |
| Agent | `agents/file/src/mascope_file_agent/main.py`; `libraries/sdk/src/mascope_sdk/_agents.py` | 1, 7 |
| Raw files UI | the Raw files pane and `DialogSampleOp.vue` | 1, 6 |

Paths under `api/`, `socket/` and `db/` are relative to
`server/backend/src/mascope_backend/`.
