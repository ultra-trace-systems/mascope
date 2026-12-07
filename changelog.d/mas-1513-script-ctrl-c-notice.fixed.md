- **Ctrl+C on a db script says the script goes on in the container.**
  Ctrl+C, or a dropped SSH session, ends the host command only: the script
  keeps running in the backend container. The command now says so, asks the
  container whether the script still runs, names the `pgrep` line to check it
  and the backend log its output goes to, points to the script's section of
  the operator guide for how to stop it, and exits with status 130. The guide
  says the same once for every script.
