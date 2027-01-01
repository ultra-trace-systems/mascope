- **A chart with nothing on its time axis is drawn on Windows.**
  There `mascope_viz` stopped with `OSError: [Errno 22] Invalid argument`
  on a PNG, SVG or PDF chart whose time axis had no mark, such as the
  spectrogram of a window without an assigned peak. It now draws the empty
  chart with the note that says why, as it does on Linux.
