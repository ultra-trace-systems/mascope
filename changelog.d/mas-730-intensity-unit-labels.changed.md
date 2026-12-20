- **Intensities are labelled in their instrument's unit, everywhere.** The
  app, the API and the exports named one intensity `counts/s`, `cps`, `ions`
  or `counts`, whatever the instrument. Each now names the unit of what it
  shows: counts on an Orbitrap and ions/s on a TOF for a spectrum point or a
  height, and for a matching result's intensity counts (a height) on an
  Orbitrap and ions/s·ns (an area) on a TOF
  (`docs/user/concepts/tables.md`, "Height, area and intensity"). No value
  changes. **A script that reads these labels must be updated:**
  - the spreadsheet export's "Total peak intensity (cps)" column is now
    "Total peak intensity", on the Samples, Match compounds and Match ions
    sheets, and each of them gains an "Intensity unit" column after "Match
    score", the unit of that row's intensity, so a script that reads the
    column by its old header no longer finds it;
  - the spectrum routes' `intensity_unit` was `counts/s` for every sample and
    is now `counts` or `ions/s`; the match visualization's traces' `unit` was
    `counts/s` and is now the spectrum's or the intensity's unit; the match
    compound and ion rows' and the peak exports' `unit` was `ions` or
    `counts` and is now `ions/s·ns` or `counts`; a script that compares these
    strings must be updated.

  A sample row (`GET /api/samples`, `GET /api/samples/{id}`) gains
  `intensity_units`, the unit of each quantity the sample's values are read
  in, which the app's charts and tables now show.
