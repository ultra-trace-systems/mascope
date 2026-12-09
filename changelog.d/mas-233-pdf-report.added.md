- **A digest's report, `report.pdf`.** `mascope-viz digest` and
  `mascope_viz.digest.build` now write an A4 report into the bundle: a
  cover with the recipe, the scope and the server's provenance, the
  authored findings, one page per chart with its caption, a methods page
  and an appendix of the data files. A chart that fails is a page that
  says so, and the rest of the report is drawn. The same digest gives the
  same bytes. `--dpi` sets the charts' resolution, 200 by default, for a
  smaller file.
