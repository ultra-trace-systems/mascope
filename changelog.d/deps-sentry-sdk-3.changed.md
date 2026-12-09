- **Error reporting runs on sentry-sdk 3, and keeps more of a request out
  of GlitchTip.** The backend and file converter report the same WARNING
  and ERROR records as before, grouped the same way, python-socketio's and
  python-engineio's errors among them. What an event carries around them is
  filtered more closely. The value of any request header, query parameter
  or stack-frame variable whose name reads as a credential, a client address
  or a whole request (`token`, `key`, `session`, `password`,
  `CF-Connecting-IP`, `X-Forwarded-For`, `request` and the like, matched
  anywhere in the name) is sent as `[Filtered]`. sentry-sdk 2 filtered a
  fixed list of names: it sent the query string whole, and the client
  address in Cloudflare's header. The traceback keeps the variables of
  Mascope's own frames only, since the web framework's frames hold the
  request whole, headers and body included, under names no filter can tell.
  The client address in the rate limits' Redis keys is filtered from the
  breadcrumbs. An exception is reported once however often it is logged,
  where sentry-sdk 2 reported it again once another event had come between.

  Performance tracing (`MASCOPE_SENTRY_TRACES_RATE`) now sends streamed
  spans, which GlitchTip stores from 7.0; GlitchTip 6 accepts and drops
  them, so the **Performance** tab stays empty until the monitoring box runs
  GlitchTip 7. Tracing stays off unless the variable is set, and no
  sessions, profiles or logs are sent.
