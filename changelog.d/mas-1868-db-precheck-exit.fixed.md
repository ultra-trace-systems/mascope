- **A database command that cannot reach Docker now fails.** Every `mascope dev db`
  and `mascope prod db` command exits 1 when Docker does not answer or no database
  is configured; it used to log the error and exit 0. The nightly
  `tooling/backup-cron.sh` also refuses to prune old dumps or report success
  unless the run made a fresh dump, and pings the failure address instead, so a
  night without a dump raises an alert rather than aging the last good dumps out.
