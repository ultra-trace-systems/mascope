- **The backend's healthcheck passes on a ready backend alone.** The compose
  probe of `GET /ready` no longer also passes on a 404, which it took while
  the deployed release had no such route: every release since v1.17.0 has it,
  so a 404 now marks the backend unhealthy. A checkout deployment rolled back
  to a release older than v1.17.0 checks that release's tag out first; the
  manual rollback in `docs/maintaining.md` says how (#3517).
