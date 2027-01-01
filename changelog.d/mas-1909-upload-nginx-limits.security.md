- **Uploads are held to the API's request and connection limits.** The two
  upload routes now carry the limits nginx already sets on the rest of the
  API: 50 requests per second per client address with a burst of 200, and 64
  requests at a time. Past them nginx answers 429. An ordinary upload, from
  the web app, the SDK or the File Agent, stays far below them.
