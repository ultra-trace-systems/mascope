- **`mascope_viz` installs its renderers as an extra.** matplotlib and plotly
  are `mascope_viz[render]`: drawing a figure, a digest or the command
  line's charts needs `pip install "mascope_viz[render]"`, and drawing
  without it says so. The Figure spec, the views and the chart kinds need
  neither.
