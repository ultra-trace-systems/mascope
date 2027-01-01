# IoniTOF test files

## `zenodo13869976_test3_7_5cycles.h5`

A trimmed copy of one PTR-TOF file from a published data set:

- **Source:** Olivier Durif, *Emissions of Volatile Organic Compounds from
  Brake Wear and Their Role in Ultrafine Particle Nucleation: Data set*,
  Zenodo, 2025. <https://doi.org/10.5281/zenodo.13869976>
- **File:** `Materials/data/PTR-MS/LMCF/test3_7.h5` in the record's
  `Archive.zip`, 65,548,661 bytes, SHA-256
  `8a2fab739d6f7b57c7280e0c0b377180c36308d436678c3dc3294ac3f962f3ff`.
- **Licence:** [Creative Commons Attribution 4.0 International
  (CC-BY-4.0)](https://creativecommons.org/licenses/by/4.0/). This copy is
  shared under the same licence, not under the repository's Apache-2.0.
- **Changed:** the file was trimmed. See below.

### How it was trimmed

`../make_fixture.py` made it from the source file:

```sh
uv run python libraries/ionicon/tests/make_fixture.py test3_7.h5 \
  libraries/ionicon/tests/test_files/zenodo13869976_test3_7_5cycles.h5
```

- Every group, dataset and attribute is copied, the attributes with their
  stored types.
- The datasets with one row per cycle keep their first 5 of 481 cycles:
  `SPECdata/Intensities` (5 × 580,001 time bins, every bin kept),
  `SPECdata/Times`, `AddTraces/*/Data`,
  `PROCESSED/MassCalibration/ParametersData` and the three
  `PROCESSED/TraceData/*Data` traces.
- One dataset is left out: `PROCESSED/AverageSpectrum/AverageSpectrum`, the
  average of all 481 cycles. No trim makes it the 5 cycles' average, and it
  alone would take 3.7 MB. Its `MassAxis` is kept.
- The datasets are rewritten with gzip level 9 and shuffle, tiny ones
  uncompressed. The values are unchanged.

The script writes the same bytes on every run, so a rebuild can be checked
against the committed file.

### What this file is not

It is not a file as IoniTOF or Ionicon's software left it. The data set's
author rewrote the files with their own tool. The `PROCESSED/` group, with
its mass recalibration, peak table and traces, is theirs, not the output of
Ionicon's PTR-MS Viewer. Their published code writes only under
`PROCESSED/`, so the spectra in `SPECdata/` and the acquisition's parameters
in `AddTraces/` should be as IoniTOF wrote them.

The instrument is a recent PTR-TOF generation, with the reduced layout of
`docs/dev/ptr_tof_support.md`: no `CALdata`, `TRACEdata` or `PTR-Reaction`
group. Its own calibration per cycle is in `AddTraces/Misc`.
