- **A database restore checks before it drops anything.**
  `mascope prod db restore` dropped the live database first, with the app still
  running, so a bad dump left nothing to go back to. It now refuses a dump it
  cannot read, and refuses a database the backend or the file converter is
  running on: stop them with `mascope prod docker stop backend file_converter`,
  or pass `--live`. It then takes a safety dump of the database it is about to
  replace, which needs free disk; `--skip-backup` leaves it out. A
  `mascope env sync` into a production environment gets the same checks and
  safety dump, so stop the app on the target first. `mascope dev db restore`
  checks the dump only. A `pg_dump` that fails, runs out of time or is stopped
  with Ctrl-C no longer leaves a partial file in the backup directory.
