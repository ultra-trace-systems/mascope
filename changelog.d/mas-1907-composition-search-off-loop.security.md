- **A composition search no longer holds up other requests.** A search by m/z
  now runs beside the worker's other work instead of in front of it, one
  search at a time, and keeps no database connection while it runs or waits.
  It ends when the client that asked for it closes the request.
