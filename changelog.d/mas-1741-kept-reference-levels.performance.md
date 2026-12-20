- **The assignment bench reads the reference's level once, not on every card.**
  The pinned reference states its level only in each row's provenance, so
  every card read each reference row through the detail route, which took the
  comparison from minutes to over an hour. The levels read are now kept by
  run in the bench's home (`compare_runs.py --levels`), and a later card asks
  only for the rows not kept yet, a failed read among them
  (`tooling/assignment_compare/README.md`).
