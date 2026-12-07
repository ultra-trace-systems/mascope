- **A file-converter event that names no user is dropped with one warning.**
  A converter progress, success, warning or error event without a user made
  the backend log an unexpected error with a traceback, and its notification
  was lost. It now logs one warning naming the event and the file, grouped
  per event in error tracking.
