- **A chart's time axis no longer folds or splits at a clock change.**
  The interactive (plotly) charts of `mascope_viz` drew each time at its
  wall-clock time, so the night clocks went back two hours drew at one
  place and a line ran back in time, and the night they went forward left
  an hour's hole. Both renderers now place each time at its instant and
  write the ticks in the display zone: the repeated hour's label shows
  twice and the skipped one not at all. A hover gives the time in the
  zone, with its UTC offset inside a repeated hour. A saved HTML figure
  and the dashboard work out their ticks again when you zoom.
