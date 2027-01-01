- **The File Agent uploads at start the files that arrived while it was
  stopped.** A file written in the watched folder during a reboot, an
  upgrade or a closed console window used to be left there for good. At
  start the agent now uploads the files it had not finished with when it
  stopped, then the files that arrived while it was stopped: at most
  `catch_up_days` old (7) and at most `catch_up_files` of them (1000), the
  newest. It keeps a record of its uploads in `state.json` beside
  `config.toml`, so a file it uploaded before is not sent again. The log
  says how many files the catch-up queued. Older versions kept no record,
  so the first start after this upgrade sends the files of the last
  `catch_up_days` again, up to `catch_up_files`: the server refuses each
  one it already holds and reports it as a failed upload.
