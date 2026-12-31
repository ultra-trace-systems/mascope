- **A coding agent can drive mascope-viz from a prompt, and its findings
  are checked.** `mascope-viz install-skill` writes the package's `SKILL.md`
  into a skills directory: the scope, store and views, the commands, the
  rules a digest's narrative keeps and a worked example. Authored findings
  are attached with `digest --findings PATH --author NAME`, or to a bundle
  made before with `digest findings BUNDLE PATH --author NAME`, and lead
  the report and the dashboard under the heading "Authored findings" with
  the author's name. `mascope-viz check-findings BUNDLE` lists every number
  in them that the bundle's `summary.json` does not hold, and exits 1 while
  there is one. Each bundle now also keeps every chart's Figure document
  under `figures/`.
