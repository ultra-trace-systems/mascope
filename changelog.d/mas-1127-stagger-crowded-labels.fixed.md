- **Crowded peak and point labels no longer print over one another.**
  A spectrum's or a Van Krevelen's labels in `mascope_viz` stood each at
  its mark, so where the largest peaks crowded their names ran together
  into unreadable text. A label that would print over a larger mark's now
  moves up to two lines further out, down for a peak under the axis, and
  is left out past that. The panel makes room for the moved labels. A
  left-out name is still in the figure's data and in its peak's hover on
  the interactive chart. Both renderers draw the same labels.
