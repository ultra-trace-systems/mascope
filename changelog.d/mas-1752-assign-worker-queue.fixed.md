- **Several sample assignments started at once all complete.** On the
  production connection pool, eight sample assignments started at once on
  one backend worker failed after two minutes with a pool timeout, some
  assign requests answered 503, and a run could stay pending until the next
  restart. A worker now runs as many sample assignments at once as its pool
  carries (two on the production pool) and queues the rest: they read
  `pending`, hold no database connection, and start as earlier runs end. A
  run whose task stops before it starts now ends failed or cancelled instead
  of staying pending.
