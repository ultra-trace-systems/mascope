- **What is computed from an instrument's files is read by its workspace's
  members only.** Asking for an instrument's latest m/z calibration
  (`GET /api/calibration/mz_calibration` with an `instrument`) and reading its
  configurations, the peak shapes and resolution functions fitted on its files
  (`/api/instrument_configs`), need at least guest in that instrument's
  workspace. A file's own configuration, asked for by the file's name, can also
  be read through a workspace holding a sample of the file, without the name of
  the file it was borrowed from, if any. Adding a configuration needs editor in
  the instrument's workspace; deleting one, and fitting one on a file
  (`POST /api/instrument_configs/fit`), need admin there. A new instrument is
  announced to the open tabs of those who may read it, no longer to everyone
  signed in. The list of instruments, with each one's name and class, and the
  ionization modes stay open to every signed-in user. `docs/authorization.md`
  has the rule: derived from files means guarded like the files.
