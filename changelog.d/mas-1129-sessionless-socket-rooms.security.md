- **A signed-out socket no longer keeps its rooms when its sign-out was lost.**
  A logout's sign-out that a Redis restart cut off partway, and whose retry
  was then lost with its worker, left the tab's socket without a session but
  in its rooms, hearing record updates until it reconnected. Each worker now
  checks its web sockets once an hour: one with no session leaves every room
  it is still in, is told it was signed out, and leaves a warning in
  GlitchTip.
