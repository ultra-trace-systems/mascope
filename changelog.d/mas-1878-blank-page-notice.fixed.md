- **The page is no longer blank while the server cannot be reached.** Opening
  the app while the backend restarted, or behind a proxy that blocks WebSocket,
  showed an empty white page. It now says "No connection to the server.
  Retrying...", and the app loads by itself once the connection is made.
