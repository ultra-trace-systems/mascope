- **A resumable upload without a file name or type is refused when it is
  created.** The server accepted such an upload and refused it only at the
  client's next step, leaving a partial file on the server and an error
  report for every file. It now answers 400 at creation, before any bytes
  move, and says which field to send. The SDK, the File Agent and the web
  app always send both.
