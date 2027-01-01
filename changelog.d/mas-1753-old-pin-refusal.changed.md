- **`mascope prod update` refuses a release older than v1.17.0 on a checkout
  deployment.** Such a backend never reads healthy under a newer checkout's
  compose file, so the update stops before it pulls anything and leaves the
  running stack alone. The message gives the way to deploy it: check the
  release's tag out and reinstall the CLI from it first. A wheel install is
  unchanged (#4168).
