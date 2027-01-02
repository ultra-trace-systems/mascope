- **The demo stack answers only on the machine it runs on.** Its web port was
  published on every network interface, past a `ufw` firewall, while its login
  and secrets are public: anyone on the same network could sign in. It is now
  published on `127.0.0.1`. Set `MASCOPE_HTTP_BIND=0.0.0.0` to open it to the
  network again; an address inside `MASCOPE_HTTP_PORT` no longer works and
  moves to the new variable. The dev stack's Postgres and Redis ports are on
  `127.0.0.1` too, with `MASCOPE_DB_BIND` and `MASCOPE_REDIS_BIND`. A running
  stack changes when it is next started with the new file.
