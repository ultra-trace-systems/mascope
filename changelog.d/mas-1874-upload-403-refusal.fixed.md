- **The File Agent no longer asks to pair again when an upload is refused for
  a missing role.** A server that answers an upload with HTTP 403 has accepted
  the machine's credential, but the agent read it as a dead one: it asked to
  pair again, up to ten times per file, or logged that the credential may have
  been revoked. It now sets the file aside at once, and the log gives the
  server's reason and says how to give the machine the editor role on the
  instrument's acquisition workspace (#4247).
