- **The File Agent waits out an outage instead of setting files aside.**
  While the server cannot be reached, or answers that it is unavailable,
  busy, out of disk space or limiting requests, the agent keeps trying each
  file for as long as it takes, up to 5 minutes between tries. It used to
  give up after about ten tries and copy the file to `failed_uploads`, so an
  outage of more than a few minutes left files a person had to put back. The
  log now says once per file that it is waiting and once that it got
  through. Refusals still set the file aside at once (#3268).
