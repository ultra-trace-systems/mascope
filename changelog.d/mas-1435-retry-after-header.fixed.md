- **A throttled request now says when to retry.** A 429 from the server's
  rate limiters (sign-in, pairing, the second factor, a password change,
  file downloads) carries the `Retry-After` header the limiter sets; the
  error handler used to drop it. Error responses now keep every header the
  refusal set (#2430).
