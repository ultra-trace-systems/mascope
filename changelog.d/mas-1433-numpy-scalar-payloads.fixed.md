- **A numpy number in a live update or an answer no longer loses it.**
  A numpy value other than a 64-bit float, such as a 32-bit float, an
  integer or a boolean, made the whole Socket.IO message vanish or the
  request fail with an error 500. It is now sent as a plain number, a
  missing one as `null`, and a warning in the server log names the event
  or the route that sent it.
