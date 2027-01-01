- **An instrument's calibration is read by its workspace's members only.**
  Asking for an instrument's latest m/z calibration
  (`GET /api/calibration/mz_calibration` with an `instrument`) needs at least
  guest in that instrument's workspace, and fitting instrument functions on a
  file (`POST /api/instrument_configs/fit`) needs admin there, as reprocessing
  the file does. A new instrument is announced to the open tabs of those who
  may read it, no longer to everyone signed in. `docs/authorization.md` has
  the rule: derived from files means guarded like the files.
