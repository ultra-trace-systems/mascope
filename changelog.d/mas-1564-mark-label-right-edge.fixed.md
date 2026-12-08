- **A span's or a rule's label near a chart panel's right edge is drawn
  whole.** A label such as "run changes" set just before a panel's right
  edge was cut on the matplotlib renderer and ran past the plot on plotly.
  A label that would pass the edge now ends at its mark instead, on both
  renderers, and still takes a line of its own where it would meet
  another label.
