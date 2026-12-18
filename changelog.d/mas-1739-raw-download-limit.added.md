- **A deployment sets its raw-file download budget.** `[backend]
  raw_download_limit` is how many source data files one account may start
  downloading in ten minutes (60 by default, as before). `0` turns the budget
  off, so a dedicated server can be copied off in bulk with an API token
  (`docs/maintaining.md`, "Raw file download budget").
