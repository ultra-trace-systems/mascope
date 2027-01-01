- **The File Agent waits out a server that is down behind a CDN.** A CDN or
  tunnel in front of the server answers 520 to 524 or 530 when the server
  host is down. The agent now waits such an outage out, as it does a 502 to
  504, instead of setting each file aside in `failed_uploads` after about
  5 minutes.
