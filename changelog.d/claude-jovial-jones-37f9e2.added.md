- **TOF peak stores written before the baseline rule can be flagged by it in
  place.** The maintenance script `reflag_tof_weak_peaks` flags weak the TOF
  peaks that are only a fit to the baseline, as a detection does now, with
  no new detection: the peaks keep their ids. It reads each file's cached
  summed spectrum on the axis its peaks were fitted on, which for a file
  calibrated after its peaks were detected is the axis its `data.h5`
  recorded, and checks that axis against the peaks' own heights. A file it
  cannot read for certain is refused and listed with the reason, and keeps
  its flags. It writes only the stores whose flag changes, removes the
  matches of the changed files' samples and sets their batches to rematch.
  It leaves each file's calibration as it was fit, so run it before
  re-calibrating a TOF instrument's files. Run it with `DRY_RUN=1` first: it
  lists how many peaks each file would turn weak and writes nothing.
  `docs/maintaining.md` has the details.
