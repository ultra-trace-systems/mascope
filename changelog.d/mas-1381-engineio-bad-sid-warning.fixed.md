- **A request for a web socket session a backend worker does not hold
  files one GlitchTip issue, not one per session.** The socket server's
  "Invalid session ..." line was an error that named the session, so each
  worker that met one opened an issue of its own. It is now a warning
  without the session's id, in the backend's log files and in one
  GlitchTip issue. The server's other web socket errors are reported as
  before.
