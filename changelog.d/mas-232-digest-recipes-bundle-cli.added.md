- **`mascope_viz` draws a digest into a bundle, and `mascope-viz digest`
  makes one.** A recipe names the charts of a digest and their parameters;
  four ship: `campaign` (every tier-1 chart), `weekly` (this week against
  the week before), `qa` and `composition`. `mascope-viz digest RECIPE`
  draws one over the scope's store into a new directory: every chart as
  PNG, SVG and interactive HTML, the data behind each as CSV,
  `summary.json` with the numbers a caption may cite, and `manifest.json`
  with the scope, the parameters, the store, the versions and what became
  of each section. A chart that fails is recorded and the rest is drawn,
  and a re-run never writes over a bundle. The report and the dashboard
  over a bundle come next.
