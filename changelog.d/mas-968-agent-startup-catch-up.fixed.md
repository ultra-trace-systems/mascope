- **The File Agent uploads at start the files that arrived while it was
  stopped.** A file written in the watched folder during a reboot, an
  upgrade or a closed console window used to be left there for good. At
  start the agent now uploads the files it had not finished with when it
  stopped, then the files that arrived while it was stopped: at most
  `catch_up_days` old (7) and at most `catch_up_files` of them (1000), the
  newest. It keeps a record of its uploads in `state.json` beside
  `config.toml`, so a file it uploaded before is not sent again. The log
  says how many files the catch-up queued. Older versions kept no record,
  so the first start after this upgrade, like a start on a new PC or with
  `state.json` deleted, records the files already in the watched folder and
  sends none of them; the catch-up works from the next start on. Files
  written while the agent was stopped for the upgrade are not sent, as
  before: upload them in Raw files.
