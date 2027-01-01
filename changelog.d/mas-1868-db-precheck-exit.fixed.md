- **A database command that cannot reach Docker now fails.** The database
  commands that check Docker first exit 1 when Docker does not answer or no
  database is configured; they used to log the error and exit 0. They are
  `status`, `create`, `drop`, `restore` and `script run` under both
  `mascope dev db` and `mascope prod db`, `mascope prod db backup create`, and
  `mascope dev db logs`, `cli` and `clone`. The nightly
  `tooling/backup-cron.sh` also refuses to prune old dumps or report success
  unless the run made a fresh dump, and pings the failure address instead, so a
  night without a dump raises an alert rather than aging the last good dumps out.
