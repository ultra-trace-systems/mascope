# Thermo `backend` Module Documentation

## Overview and Environment Setup

The backend module provides a **reader-backend seam** for `mascope_thermo`, allowing the library to switch between proprietary and open-source data readers.

- **Default Environment**: The open-source Rust-based [`OpenTFRaw`](https://github.com/Sigilweaver/OpenTFRaw) reader is the default backend.
- **Thermo Opt-in**: To use Thermo's [`RawFileReader`](https://github.com/thermofisherlsms/RawFileReader), users must:
  1. Set the `MASCOPE_THERMO_BACKEND` environment variable to `thermo`.
  2. Point `MASCOPE_THERMO_DLL_DIR` to the directory containing the proprietary Thermo DLLs.
- **Dependencies**: The default path requires the `opentfraw` package from PyPI. .NET loading for the Thermo backend is performed lazily to ensure the package imports without requiring proprietary binaries.

## Backend Resolution

Backends are resolved through the `open_backend(datafile_path)` function.
It selects the implementation based on the `MASCOPE_THERMO_BACKEND` environment variable.
Public functions in `mascope_thermo` are backend-agnostic, interacting only with the resolved instance via a standardized protocol.

### A file written without a run header

An acquisition that ends before it records anything leaves a raw file that holds its front (file header, sequence row, raw file info) and the instrument method, and no run header.
The run header is the index to a controller's scans, so nothing in such a file can be read, including whatever scans an acquisition cut off later had already written.

Neither reader reports the condition.
OpenTFRaw finds every run header address zero and reads a run header at offset zero instead, which puts the stream addresses it then follows among the bytes of the instrument method.
An address larger than the filesystem lets a file be has the seek refused, `I/O error: Invalid argument (os error 22)`; a smaller one is sought to and the read finds nothing there, `unexpected end of file at offset 0x2700000026 (needed 4 bytes)`.
Which of the two a file earns turns on where its method happens to lie, and the second carries the address in its text, so it reads differently for every method.
The Thermo library opens the file and fails selecting an MS controller it does not have.

Both backends therefore ask the file itself once their reader has failed to open it (`mascope_thermo.run_header.records_no_run_header`), and raise `UnfinishedAcquisitionError` when every run header address in its raw file info is zero.
It is a `NoScansFoundError`, so callers built on the scanless-file handling need no arm of their own, and the file converter reports it as a property of the data rather than a fault.
The question is only asked of a file that already failed to open, and answers no for anything it cannot follow: a file cut short, a file that is not a raw file, a format version other than 64 and 66.
Those keep failing with the reader's own error.

### Scan events the reader misread

OpenTFRaw derives a scan's analyzer, polarity, MS order and filter, and the calibration `profile()` converts frequency to m/z with, from the scan's event.
A file whose events it reads from the wrong bytes gets noise in all of them, and nothing in the scan table tells that noise from data but one thing: an analyzer the instrument cannot have.
So the OpenTFRaw backend refuses a file whose instrument model, as OpenTFRaw names it, is an `Exploris` or an `Exactive`, when any of its scans reads as an analyzer no Orbitrap instrument has (anything but FTMS and ITMS) or as none, whatever made the events misread (`mascope_thermo.scan_events`).
The refusal is `MisreadScanEventsError`, a `ValueError`, so its text reaches the file's status, and it counts the scans read as each analyzer, so a refusal can be judged from the status alone.
A model with other analyzers, or one OpenTFRaw cannot name, is not judged.

An ion-trap scan is not refused, though no Exploris or Q Exactive records one, because the model is a match on the file's free text: OpenTFRaw takes the first registry name it finds in the file's first 64 KB, which holds the sequence row's sample name, comment and paths, and reads the instrument's own InstID record only when it finds none there.
Its registry tries every Exploris and Q Exactive name before the LTQ Orbitrap ones and has no Orbitrap ID-X, so a hybrid's file whose comment or method path names a Q Exactive is read as a Q Exactive's, and its ion-trap scans are what a hybrid records.
A misread that lands only on the FTMS and ITMS codes therefore goes unseen; in the one misread public file measured, 1,225 of the 4,114 scans OpenTFRaw 2.0.0 did not read as FTMS read as other analyzers or none.

The check runs in `OpenTFRawBackend._all_scans`, on the `scan_table()` every scan selection reads anyway, so opening a file costs what it did, and what reads no scan event (`created()`, `method_file()`, `instrument_details()`) is still answered.
The converter's two censuses, `acquisition_params` and `scan_streams`, degrade any other reader failure to a warning and pass this one through, so a refused file fails once, at the first property that selects scans, with the refusal's text.
A file converted on misread events before the check is refused by every raw read of it since, and creating a sample item over one fails with the refusal, rather than with "no scans of the polarity".
Of 166 Orbitrap-only files measured with OpenTFRaw 2.0.0 (the demo bundle's 161, the two committed sample files, and two public Q Exactive Plus runs), it refused one: a public Q Exactive HF-X PRM run (PRIDE PXD021080) whose event stream is not one record size, and of whose 4,142 scans OpenTFRaw read 1,225 as an analyzer no Orbitrap instrument has or as none, and 2,889 as ITMS (GitHub #2394).

The two causes of a misread found so far are both read right by the pinned reader, OpenTFRaw 3.1.0, which walks a version-66 stream of more than one record size by the lengths its records carry, wherever the walk ends exactly at the stream's end.
One is the targeted MS2 scan run from an inclusion list, which stores the list entry's name after its body (GitHub #2391, Sigilweaver/OpenTFRaw#86); the other is the multiplexed scan of a PRM run, which stores one reaction per precursor (Sigilweaver/OpenTFRaw#87).
On the PXD021080 run, 3.1.0 reads all 4,142 scans as FTMS, and every scan's filter agrees with the Thermo library's.
Measured with 3.1.0, the check refuses none of 434 Orbitrap files: the demo bundle's 161, the two committed sample files, the 270 Orbitrap files of the internal regression corpus (four of them targeted MS2 with a named inclusion list) and that run.
`test_named_scan_events.py` gives a committed sample file a named record and asserts the backend reads it as the file without one.

### A profile with no m/z

OpenTFRaw converts a scan's profile from frequency to m/z with the calibration it reads from the scan's event.
From 3.0.0 on it gives `NaN` for each point of a scan whose calibration layout it does not know, where 2.0.0 gave the frequencies themselves, which Mascope drew as m/z.
Unchecked, a `NaN` m/z goes without a word: the m/z range mask of `profile_per_scan` drops every such point, so the scan comes back empty, and in `average_profile` it turns the frequency grid's minimum and every cell index `NaN`, so the average of a selection holding the scan comes back as one `NaN` point, every other scan's signal lost with it, and is cached as the file's sum signal.

So the OpenTFRaw backend refuses a file when any point of a scan's profile has an m/z that is not finite (`mascope_thermo.scan_events.refuse_unconverted_profile`).
The check runs in `OpenTFRawBackend._profile`, which every profile read goes through (`profile_per_scan`, and `average_profile` with `average_centroids` on top of it), and not when the file opens: checking there would decode every profile of the file on every open.
So a selection without the scan still reads.
The refusal is `UnconvertedProfileError`; it names the scan, how many of its points have no m/z, and the reader's version.
It is a `MisreadScanEventsError`, and so a `ValueError`, whose text reaches the file's status: a calibration layout the reader does not know is an event it misread or one newer than it, so every handler that lets a misread file's refusal through, rather than take it for an empty selection, lets this one through too.
`load_signal` (`mascope_signal.compute`) is the one on a profile path: it raises the refusal rather than answer with an empty signal.
Ingest meets it in the instrument-function fit, whose file-level sum signal averages the file's MS1 scans, so the file fails there, before anything is cached.
The converter does not count it a routine failure and logs it with its traceback: such a file needs an OpenTFRaw release that knows its instrument's layout.
The Thermo backend has no such check, since RawFileReader converts the m/z itself.

Measured with 3.1.0, the check refuses none of 434 Orbitrap files: the demo bundle's 161, the two committed sample files and the 271 Orbitrap files of the internal regression corpus, 14,633 scans in all.
No file with a layout the reader does not know is in reach, so `test_unconverted_profile.py` gives the backend a stand-in reader that returns `NaN` m/z, as OpenTFRaw documents (GitHub #2518).

## API Contract: `ReaderBackend`

All implementations must satisfy the `ReaderBackend` protocol, which defines a capability interface rather than emulating specific .NET objects.

### Core Capabilities

- **Data Access**: Profile arrays, centroids, multi-scan averaging, and XIC.
- **Metadata**: Access to run headers and per-scan trailers.
- **Standardized Units**: Scan times are converted from the backend-reported minutes to **seconds** for the public API.

### Standardized Field Sets

To ensure consistency across backends, the following field sets are enforced:

- **`INSTRUMENT_FIELDS`**: Serialized instrument metadata including `Model`, `SerialNumber`, and `SoftwareVersion`.
- **`SCAN_STAT_FIELDS`**: Per-scan statistics such as `BasePeakIntensity`, `TIC`, `ScanType`, and `IsCentroidScan`, named as in Thermo's `ScanStats`. Both backends return every field for every scan. OpenTFRaw fills them as follows:
  - `ScanType` is the scan filter as OpenTFRaw renders it (see [Scan Streams](#scan-streams) for how the renderings differ), and `IsCentroidScan` is read from that filter's scan data type.
  - `ScanEventNumber` is the trailer's `Scan Event:` minus one.
  - The UV, PDA and analog detector fields (`Frequency`, the wavelength fields, `NumberOfChannels`, `IsUniformTime`, `AbsorbanceUnitScale`, `WavelengthStep`) hold the fixed values Thermo's `ScanStats` holds for every MS scan (`MS_SCAN_DETECTOR_STATS`).
  - A field a backend cannot read is `None`. For OpenTFRaw that is `CycleNumber` alone (`OPENTFRAW_UNAVAILABLE_SCAN_STATS`), which nothing decodes. `PacketCount`, `SegmentNumber` and `ScanEventNumber` are read from the scan index (`data_size`, `scan_segment`, `scan_event`, exposed from 1.5.0 by [Sigilweaver/OpenTFRaw#56](https://github.com/Sigilweaver/OpenTFRaw/pull/56)), which is where Thermo reads them too; all three equal Thermo's values on every scan measured, and `test_backend_parity` asserts them per scan. `ScanEventNumber` previously came from the trailer's `Scan Event:` as a stand-in, and the two agree on every scan. How strong that agreement is differs by field: the packet size varies per scan, and two corpus files run eight and four scan events, so the event was compared across 0..7 and a mapping off by a constant would have shown; every file in reach is in segment 0, so `SegmentNumber` is confirmed to come from the right place but not against a varying value. Where the index holds `0xFFFF` for a field never set, Thermo reports `-1` for the scan event and `0` for the segment. That is every scan of an acquisition started with no method loaded: 14 of the internal regression corpus's 185 files, whose trailers say `Scan Event: 0`, and both backends report `-1` and `0` for them.
- **The trailer** is the instrument's own table of per-scan acquisition settings (`FT Resolution:`, `AGC Target:`, `Ion Injection Time (ms):` and dozens more), so it is not a fixed field set: its labels depend on the instrument. Both backends report it whole, under the same labels in the same order (`scan_trailer`, `scan_acquisition_settings`). OpenTFRaw reads it with `scan_parameters()`. The values keep each backend's types:
  - The Thermo library gives text: numbers rounded to the digits it displays (`0.11`), in the invariant culture on every server, since `load_dotnet` pins it; switches as `On`/`Off` or `Yes`/`No`; an empty string for a section heading such as `=== Mass Calibration: ===:`. An `acquisition_params` captured before the pin holds the reading server's own format instead, where that writes a decimal comma (`0,11`) and under ICU cultures such as sv-SE the minus sign U+2212; `trailer_float` reads either.
  - OpenTFRaw gives the stored values: numbers at full precision (`0.11146822731511463`), `True`/`False`, and `None` for a section heading.

  What Mascope computes with is read as stored under both backends (`trailer_numbers`), never from the text: the Thermo library gives a field's stored value through `GetTrailerExtraValue`, and the trailer's header (`GetTrailerExtraHeaderInformation`) says by each field's data type which fields store numbers. That is the conversion parameters B and C of the calibration identity and the MS2 isolation width. A field the file types as text is no number under either backend, even where its text reads as one, so a width held as text is no width. `trailer_numbers` reads no text, so the .NET culture the library writes its text in cannot reach these numbers. What has been measured:

  - On the committed sample files, the two backends give the same number, to the last bit, under every numeric label of every scan, read in the invariant culture `load_dotnet` pins (`test_trailer_numbers_match_thermo`). B, C and the isolation width of the negative-mode file's first scan are the same again in the fi-FI, de-DE and sv-SE cultures (`test_dotnet_culture.py`).
  - On the demo bundle's 161 raws and two public Q Exactive Plus runs, 63,966 numbers over 1,182 sampled scans agree between the backends, and so does the isolation width over the 6,255 MS2 scans of one of the runs, a DDA acquisition.
  - The fields those files store numbers in are `LONG` and `DOUBLE`. None uses `FLOAT` or a short integer type, which are read the same way but have not been measured.

  On the internal regression corpus, the demo bundle and the committed sample files (345 Orbitrap files, all of their scans MS1), the backends report the same labels on every scan, and every value agrees within the digits the Thermo library displays. None of those trailers repeats a label. `scan_parameters()` returns a dict, so a label an instrument repeated would appear once in OpenTFRaw's table and each time it occurs in the Thermo library's; `test_scan_acquisition_settings_match_thermo` fails on such a file and names the label.

## Public Methods

The `ReaderBackend` protocol defines the standard interface for all backend implementations.
All methods returning time values convert internal units (minutes) to **seconds** for consistency.

### File and Instrument Metadata

- **`created()`**: Returns the creation timestamp of the raw data file.
- **`instrument_details()`**: Returns a dictionary of instrument metadata (e.g., Model, SerialNumber) as defined by `INSTRUMENT_FIELDS`. OpenTFRaw fills `Model` and `Name` only. From 2.0.0 it falls back to the InstID block when a file has no embedded instrument method ([Sigilweaver/OpenTFRaw#59](https://github.com/Sigilweaver/OpenTFRaw/issues/59)), so such a file now reports a model where it reported none -- under OpenTFRaw's registry name, which can be shorter than the Thermo library's string (`Q Exactive Plus` against `Q Exactive Plus Orbitrap`). Nothing keys on it: the scan signature does not include the model, and the only readers are the census line `mascope file scans` prints and the file's stored metadata.
- **`num_scans()`**: Returns the total number of scans in the file.

### Scan-Level Metadata

Scan selection reads metadata only. The OpenTFRaw backend builds it from `scan_table()`, which reads the scan index and the scan events and touches no peak data; `iter_scans()` would decode every scan's arrays for a selection that only looks at times, polarities and MS orders. On the longest file of the internal regression corpus (1,486 scans) that is 88.9 ms against 19.0 ms, and on a 61-scan file of similar size 22.5 ms against 0.8 ms. `xic()` reads the peaks it needs per scan, for the scans it selected.

- **`polarities()`**: Returns the set of polarities (`+`, `-`) present in the file.
- **`scan_times(polarity, t_min, t_max, ms_type, stream)`**: Returns the start time in seconds of each selected scan.
- **`tic_per_scan(polarity, t_min, t_max, ms_type, stream)`**: Returns the start times and Total Ion Current (TIC) of the selected scans.
- **`scan_statistics(polarity, t_min, t_max, ms_type, stream)`**: Returns the selected scans' metrics (e.g., BasePeakIntensity, ScanType) defined in `SCAN_STAT_FIELDS`, plus `MsType`, with the same keys from both backends.
- **`scan_acquisition_settings(polarity, t_min, t_max, ms_type, stream)`**: Returns the selected scans' trailers as one table: `header_labels`, the trailer's labels, and `settings`, each scan's values in label order. A file defines its trailer's labels once for all of its scans. OpenTFRaw fills each row by label, so a scan whose trailer lacks a label, or that has no trailer record, gets `None` there and the table keeps a single label list.
- **`scan_filters()`**: Returns every scan's number, start time in seconds, filter text and experiment, in acquisition order, with no scan left out. The experiment is the method segment and the scan event that produced the scan: a method numbers its scan events within each of its segments, so the pair is what names one. Both are read from the scan index and counted from 1, as the method and the trailer's `Scan Segment:` and `Scan Event:` count them, and both are `None` where the file records no event. `scan_statistics()` reports the same two index words as the Thermo library does, from 0 with `-1` for an unset event; `_method_scan_event` is the one bridge between the conventions.
- **`scan_rows(polarity, t_min, t_max, first_scan, last_scan)`**: Returns the file's scan table: one row per scan under its scan number, the scan's `scan_statistics()` entry followed by its trailer under the trailer's labels, every row carrying every label. Like `scan_filters()` it describes the file rather than selecting from it, so scans of every MS order are in it and none is left out, not even an outlier first scan. The arguments narrow which scans are described, both ends of a range included, and scans that match nothing are an empty table rather than an error. No peak is read: this is what `GET /api/sample/files/{id}/scans` serves.
- **`scan_trailer(scan_number)`**: Returns one scan's trailer, the instrument's own `{label: value}` table. Values are text from the Thermo backend and typed scalars from OpenTFRaw.
- **`trailer_numbers(scan_number, labels, trailer)`**: Returns the numbers one scan's trailer stores under `labels`, as stored and as floats, the same under both backends; a label under which it stores text, a switch or a heading is left out, as is a number that is not finite. `trailer` is the scan's `scan_trailer()`, where the caller read it already: OpenTFRaw's holds the stored numbers, so that backend takes them from it, and the Thermo backend reads them from the file whatever is given.
- **`acquisition_parameters(max_scans, scan_numbers)`**: Summarises the trailers of up to `max_scans` scans, sampled evenly from `scan_numbers` (every MS1 scan by default), into the values constant across them and the names of those that vary.
- **`scan_indices(polarity, t_min, t_max, ms_type, stream)`**: Returns the 1-based numbers of the selected scans.
- **`mass_range()`**: Returns the run's `(low, high)` m/z range.
- **`run_time_range()`**: Returns the run's start and end times in seconds, as the MS controller's run header records them: OpenTFRaw's `controllers()`, the Thermo library's `RunHeaderEx`. Not the first and last scan's start times, since a trailing scan can carry the time 0.

### Data Access and Processing

- **`profile_per_scan(polarity, t_min, t_max, ms_type, mz_min, mz_max, stream)`**: Retrieves the raw profile m/z and intensity arrays of each selected scan, with the scan times.
- **`scan_profile(scan_number)`**: One scan's profile, `(mz, intensity)`, as the reader returns it, for a caller that reads a few scans by number. OpenTFRaw returns the points the file stores; the Thermo library also returns the zero-intensity points it adds around each run of them.
- **`centroid_flags(scan_number)`, `centroid_masses(scan_number)`**: The flags and the m/z of every centroid a scan stores, in one order, so the two pair up centroid for centroid: flagged centroids included, and those without FT label data, which `centroids_per_scan` leaves out. The axis fingerprint reads the lock mass a scan was corrected with off them, the centroid flagged Reference.
- **`centroids_per_scan(polarity, t_min, t_max, ms_type, mz_min, mz_max, stream)`**: Retrieves the centroided peaks (m/z, intensity, resolution, S/N) of each selected scan: those with FT label data, a finite resolution and a finite S/N, under both backends.
- **`centroids_meta()`**: Returns every scan's centroid m/z, intensity, resolution and noise, decoded from its centroid labels.
- **`iter_centroids_meta()`**: The same, one scan at a time and in scan order: `(scan_number, time_s, data)`. A scan is decoded when its turn comes, so a caller that hands each scan on before taking the next holds one scan's arrays instead of the file's. `RawFileMetadataLegacy.iter_json()` writes the metadata document this way, which is how `GET /api/sample/files/{id}/metadata` sends a body of hundreds of megabytes without building it.
- **`average_profile(scan_indices, ppm, average)`**: Averages the selected scans' profiles in the frequency domain, where an ion's peak lines up across scans, and converts the result back to m/z, each peak on the intensity-weighted mean of the scans' calibrations. The result is the measured signal, which is also what the spectrum views draw.
- **`average_centroids(scan_indices, ppm, average)`**: Returns an approximation of centroids derived from an averaged profile. Like `centroids_per_scan`, it leaves out a centroid whose resolution or S/N is not finite: OpenTFRaw pools no such label, and the Thermo backend drops the one the vendor library's average reports (intensity 0, resolution infinite).
- **`xic(mzs, ppm, polarity, t_min, t_max, ms_type, stream)`**: Generates an Extracted Ion Chromatogram within `ppm` of each target m/z across the selected scans.

### MS2 Specific Methods

- **`ms2_events_by_scan(polarity, t_min, t_max)`**: Decodes and returns the precursor m/z and activation (e.g. `hcd40.00`) for MS2 acquisition events. The activation is what separates the steps of a stepped-energy acquisition, whose scans share one precursor.
- **`ms2_acquisition_info(polarity, t_min, t_max)`**: Returns the MS2 isolation width every scan shares, each MS2 scan's own width, as stored (`trailer_numbers`), and each MS2 scan's collision energy, the text of its trailer's `HCD Energy V:`. A scan whose trailer has no such label, as where an instrument writes `HCD Energy:` or `HCD Energy eV:` instead, has the energy `""` under both backends. The shared width is `None` when the scans store more than one, as under a targeted method that sets the width per event or per inclusion-list entry; the MS2 summary then gives each parent peak group its own width. A file none of whose MS2 scans stores a width raises a `ValueError`.
- **`ms2_centroids_for_scans(scan_indices)`**: Retrieves centroid data specifically for a set of MS2 scans.

## Scan Streams

`mascope_thermo.scan_filter` parses a scan filter (`FTMS - p NSI Full ms [40.0000-600.0000]`) into the signature that tells scan streams apart: analyzer, polarity, scan data type, source, source fragmentation, FAIMS CV, scan mode, MS order, the precursors of targeted MSn scans, and the scan ranges. `mascope_thermo.streams.scan_streams` groups a file's scans into streams, and reports per stream its scan event, scan count, blocks and time span, plus, for an MS1 stream, the acquisition parameters of its own scans. The converter stores the result in `.props` as `scan_streams`.

**A stream is the scans of one experiment of the acquisition method.** A method is built of experiments, each defining its scan parameters, and every scan records the one that produced it: its scan event, numbered within its segment (`scan_filters()`). So an MS1 scan belongs to its signature plus FT resolution *and* its segment and scan event, and two experiments are two streams whatever sets them apart - including a microscan count or an AGC target, which no filter shows.

- **What a stream is, and what it is called, are two things.** Its identity is `signature_key` - the signature and resolution as one line, `FTMS - p NSI Full ms [40.0000-600.0000] R=120000` - with `scan_segment` and `scan_event`, and it reads the same in every file of one method. Its `key` is its name in its own file: the `signature_key`, closed by the experiment only where another experiment of the same file shares the signature, as `... R=120000 event=2`, or `... R=120000 segment=2 event=1` outside the method's first segment. So a key is unique within a file and **not** stable across files: a run stopped before a repeated experiment came round again names the first one by its signature alone. Never compare streams across files by key, and compare the part of the identity the comparison is about: the method binding's signature class is built from `signature_key` alone, so it does not move with a method's layout, and no class moved when streams began to follow the experiment.
- **Nearly every file keeps the keys it had** before streams followed the experiment, because its signatures already separate its experiments: on the internal regression corpus that is 183 of 185 files. The other two repeat a scan definition later in their method, and go from four streams to eight and from two to four, each repeat one contiguous block.
- **A file that records no event** - an acquisition started with no method loaded, 14 of the 185 - is grouped by signature and resolution alone, as before, and its streams carry `scan_segment` and `scan_event` as `None`. A setting changed by hand part way through leaves no mark in it.
- **MSn scans are grouped by signature and resolution alone**, whatever they record, and an MSn stream carries neither `scan_segment` nor `scan_event`: a missing key says "not grouped by it", where `None` says "the file records none". Whether a dependent scan's event counts its experiment or its place in the cycle is not measured - four files of the internal regression corpus hold data-dependent MSn scans, and none has been read for it - and a family split by it would be one stream per slot.
- **The pair is how the vendor library addresses a method's events; a second segment is not measured.** `IScanEvents` (`ThermoFisher.CommonCore.Data.Interfaces`, the type of an open file's `ScanEvents`) gives a count of `Segments`, `GetEventCount(segment)` for each, and `GetEvent(segment, eventNumber)`: an event has its number within a segment. On the 171 corpus files that record events, every scan's pair is one of the pairs its method's own table holds, and `test_scan_experiments_are_in_the_methods_table` asserts the same on the committed files where the Thermo library is installed. Every one of those files is in one segment, so grouping on the pair changes nothing there, and that a second segment starts again at event 1 is read off the interface, not off a file. It is what keeps a segmented method from pooling the event 1 of each of its segments.
- **Both backends read the same experiment** for every scan of all 185 files. `test_scan_experiments_match_thermo` asserts it per scan on the committed files where the Thermo library is installed, and a scripted reader on each side holds both wirings wherever the suite runs.

The two backends render some filters differently, because OpenTFRaw does not render every token of the filter.

- **`lock`.** The Thermo library writes `lock` on each scan that found its lock mass (its trailer's `Number of LM Found` is above zero), and OpenTFRaw never does ([Sigilweaver/OpenTFRaw#58](https://github.com/Sigilweaver/OpenTFRaw/issues/58)). `lock` describes one scan's outcome, so it is left out of the signature.
- **Other tokens OpenTFRaw leaves out:**
  - the source fragmentation of a scan acquired with in-source CID (`sid=20.00`, [Sigilweaver/OpenTFRaw#57](https://github.com/Sigilweaver/OpenTFRaw/issues/57)) up to 2.0.0; 3.1.0 renders it from the trailer or the method, as [Keys OpenTFRaw 3.1.0 renamed](#keys-opentfraw-310-renamed-sid) says;
  - the FAIMS compensation voltage (`cv=`);
  - flags such as wideband activation (`w`) and multiplexing (`msx`);
  - the `{segment,event}` prefix.

  The signature leaves out the prefix too. The others stay in it, so where a file carries one, the stream keys differ between the backends. On an LTQ FT Ultra file the MS2 stream is `ITMS + c ESI d w Full ms2 ...` under the Thermo library and has no `w` under OpenTFRaw. Scans that differ only in such a token pool into one stream under OpenTFRaw.

  The `lock` and `sid=` issues are still open upstream, though 3.1.0 renders `sid=` itself. The values are partly reachable without the rendering -- every scan carries `is_wideband`, and from 1.6.0 the scan dictionaries carry `faims_cv` and an `extra` table with the source-CID energy and the lock-mass count -- but composing the tokens here was considered and **declined**:

  - `sid=` would not have closed the gap it existed for under 2.0.0. The `extra` entry is a lookup of the trailer's source-CID label, not the scan event, and the one corpus file whose census differed carries no such label at all. Composing it would have made the filters agree on the files that never disagreed and still disagree on that one. 3.1.0 closed that file's gap by reading the energy from the method, so nothing is left for composing to do.
  - `lock` is deliberately outside the signature, so composing it changes no key. Its `extra` entry also falls back from the number of lock masses *found* to the number the method *configured*, which is a different quantity and not the one the Thermo library writes `lock` from.
  - `cv=` is reachable and is part of the signature, but nothing here acquires with FAIMS: every corpus and demo file reports the voltage off. Rendering it would put untested text into a key that routes.

  So the asymmetric comparison in `test_backend_parity._assert_same_filter` stays as it is: whatever OpenTFRaw writes must agree, and what it omits is allowed. Tightening it is worth revisiting when a FAIMS file lands in the corpus, or when the upstream issues close. The corpus's source-CID file, a Q Exactive Plus SIM file whose method sets 20 eV, agrees between the backends from 3.1.0.
- **Precision.** OpenTFRaw writes m/z to four decimals, where the Thermo library follows the file's precision. The parser normalises numbers to four decimals, but it cannot undo a rounding, and the two round different numbers for a scan range bound. The method holds the bound as a double, `181.636952`, which the Thermo library rounds to `181.6370`. OpenTFRaw reads it as a single-precision float, `181.636948`, and writes `181.6369`. Some MS2 scan ranges were keyed apart this way ([#2658](https://github.com/ultra-trace-systems/mascope/issues/2658)). So the Thermo backend writes each bound of the filter's scan ranges itself (`_thermo_filter_text`): the library's own number, narrowed to single precision, at four decimals. That is OpenTFRaw's text, and an OpenTFRaw key is unchanged by it. The MS2 scan records' `low_mass` and `high_mass` are read from the same text.

On the internal regression corpus under OpenTFRaw 2.0.0, the census agreed between the backends on 184 of the 185 files, and the one difference was `sid=`. Under 3.1.0 that file agrees: on the 233 Orbitrap files of the corpus's core and heavy tiers, no census differs on `sid=`, and both backends key that file `FTMS - p ESI sid=20.00 SIM ms [123.4244-127.4244] R=280000`. Three MS2 files added since differed in the fourth decimal of an MS2 scan range's upper bound, in 33 MS2 streams between them; with the bounds written as above they agree ([#2658](https://github.com/ultra-trace-systems/mascope/issues/2658)). Another three files, each a single scan, used to open only in the Thermo library: OpenTFRaw's search for the trailer's layout failed on some files of fewer than five scans ([Sigilweaver/OpenTFRaw#54](https://github.com/Sigilweaver/OpenTFRaw/pull/54)). That is fixed from 1.5.0, and the pinned reader now carries the fix, so all 185 open.

### Selecting one stream

Every method that selects scans by polarity, time and MS order also takes `stream`, a stream key from the census, and so do the public reads built on them in `mascope_thermo.thermo` (`get_signal`, `compute_sum_signal`, `get_tic_per_scan`, `get_scan_timestamps`, `get_peak_timeseries`, `get_centroids`, `get_centroids_per_scan`). The MS2 reads do not take one yet. `None`, the default, selects as before, and reads no key.

- **The keys are the census's.** Selection compares `stream` with `mascope_thermo.streams.scan_stream_keys`, the function `scan_streams` groups by, so the scans selected for a stream are the ones the census counted into it. A backend reads the keys once per open file: a key holds the FT resolution, which is a trailer read per scan.
- **A stream is selected within the other filters.** A key of another polarity or MS order than the one asked for selects nothing, so a fragmentation stream needs `ms_type="Ms2"` or `None`. A selection that finds no scan raises `NoScansFoundError`, which names the stream.
- **A key the file does not hold is not an empty selection.** It raises `UnknownStreamError`, which lists the keys the file does hold: all of them in `.held`, and the first eight in its message, which travels into logs and has to stay bounded on a file of many streams. That error is deliberately neither a `NoScansFoundError` nor a `ValueError`: the code above the reader takes an empty selection to mean a polarity the file does not carry, or a window with nothing in it, and would read a stale key the same way. A key can go stale without being mistyped, because it is a name: the name of one experiment depends on what else its file holds, on the backend that rendered its filter, and on the version of the code that keys. A file with no scans holds no key, and a stream asked of it is the empty selection the scanless-file handling expects.
- **A key selects under the backend whose census reported it, and only there.** The backends render some filters differently (above), so they can key the same scans differently. Usually the other backend then holds no such key, and says so. Where it pools scans, it does not: on a file that records no experiment, with two scans rendered `... sid=20.00 Full ms [40.0000-160.0000]` and three without the token, the plain key selects scans 3 to 5 under a rendering that keeps `sid=` and scans 1 to 5 under one that drops it. Under 2.0.0 one corpus file had the `sid=` difference; under 3.1.0 none has.
- **The first scan.** A file's first scan is left out of every selection when its TIC is five times the median of the others or more. With no stream given, the others are every other scan of the file, of any polarity and MS order. With one given, they are the other scans of the first scan's own stream - the scans that measured what it measured - and a stream that does not hold the first scan loses nothing. On a file with one stream the two are the same comparison, so its stream selects exactly what no stream selects.

  On a file with several, they need not be. Of the internal regression corpus's two such files, one loses its first scan to the file-wide comparison and keeps it under its stream: its TIC equals the median of its own experiment's other scans, and is sixty times the file's median only because the other polarity's scans are that much weaker.
- **A reader upgrade can rename a stream.** A key is built from the filter the reader renders, so a reader that renders a token its predecessor missed names the same scans anew (next section).
- **On the corpus**, under both backends: each of the 195 streams selects the scans the census counted into it, less a first scan left out in eleven single-stream files; the backends select the same scans for every key both report; and the selections of a file's streams together are the default selection in 184 of 185 files, the one above being the other.

### Keys OpenTFRaw 3.1.0 renamed: `sid=`

OpenTFRaw 2.0.0, the reader up to release 1.13.0, renders no `sid=` token at all.
OpenTFRaw 3.1.0 renders `sid=<eV>` on a scan whose source CID energy is above 0.
It takes the energy from the scan's trailer where the trailer has a source CID field (every Exploris file of the corpus has one), and otherwise from the method, which it reads as a compound-file stream (Sigilweaver/OpenTFRaw#77).
A Q Exactive's trailer has no such field, so its method decides.
A file of such a method converted under 2.0.0 keeps keys without the token, and its stream key and `signature_key` gain it under 3.1.0: `FTMS - p ESI SIM ms [123.4244-127.4244] R=280000` becomes `FTMS - p ESI sid=20.00 SIM ms [123.4244-127.4244] R=280000` (GitHub #2492).

What still reads the old key:

- **A per-stream peak store** labels its peaks by key, and per-stream calibration and matching select scans by that label. Under 3.1.0 the reader holds no stream of the old name, so the selection raises `UnknownStreamError`.
- **A method binding** builds its signature class from `signature_key`, so files of such a method converted after the upgrade start a new binding row. With `method_binding = "shadow"`, the default, nothing routes on it.
- **`acquisition_stream` rows** are matched on file and key. Re-processing such a file writes a row of the new key and deletes the old one, unless a sample item still reads it: then the old row stays beside the new one (`sync_stream_rows`, reported as `StreamRows.kept`).

Measured before 3.1.0 shipped, on every production site's stored Orbitrap files (about 740,000 on eight servers, read-only; MAS-426):

- **No per-stream store holds a key 3.1.0 renames.** Every file stored per stream, on every site, carries the source CID field in its trailer at 0 eV, so 3.1.0 adds no token to it. The failure above meets no stored file.
- **No stored key, census, stream row or binding carries `sid=`**, as 2.0.0 never rendered it.
- About 62,000 files on three sites are decided by their method. Six files of one site, of the method the corpus file comes from, measure that file's window and gain the token; four more of the same method name, edited to other windows, may. The rest are of methods the corpus does not hold, so they are not decided. All of them are stored pooled.

So nothing needs re-processing for this. A pooled file re-processed under 3.1.0 takes the new keys, and with them its stream rows; bindings of an affected method split once, in shadow. Stream selection is not made to match a key that differs only by `sid=`: a key that matched both would select the scans of two experiments where a file holds both.

## Underlying Algorithms

### Frequency-Domain Averaging

The `average_profile` algorithm operates in the **frequency domain**.

- **Grid**: One point per native FFT bin, at the mean of the frequencies the scans sampled in it; a constant **0.2 ppm** m/z grid only for scans without Conversion Parameters.
- **Sum**: Each scan is interpolated onto the grid and added from **0.5** bin before its first stored sample to **0.5** bin after its last, which takes in the grid points of its own end samples, and nowhere further than **2.0** bins from one of its samples, so it adds nothing across the stretches it stored nothing in.
- **m/z Axis**: The frequency grid is converted back to m/z peak by peak. Each profile peak, the samples between two valleys, is written on the mean of the scans' Conversion Parameters B and C weighted by what each scan contributes to its tallest sample, which is the calibration its averaged centroid sits on. Neighbouring peaks that would cross share one calibration. Nothing is fitted to the centroids.
- **S/N Scaling**: Averaged Signal-to-Noise is scaled by $n/\sqrt{N}$.

### Averaged Centroids and Baseline

- **Peak Sourcing**: Peak heights are refined from the profile apex within a 3.0 ppm window.
- **Centroid Merging**: Centroids are merged if their gap is below **0.5 \* local FWHM**.
- **Zero-filling**: Baseline zeros are placed 2.0 ppm outside cluster edges; a gap narrower than 4 ppm takes one zero, at its middle.
  A cluster ends where the step to the next occupied bin exceeds **4.0 \* the median step**, both relative, so in bins the threshold is lower the higher the m/z. The step is read off the frequency grid, so the boundaries do not depend on the calibrations the peaks are written on; it is read off the m/z axis only for scans without Conversion Parameters.
