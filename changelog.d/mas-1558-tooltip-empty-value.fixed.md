- **A tooltip no longer stays on screen after its text goes away.** When a
  control's tooltip turned empty in the moment between the pointer reaching
  the control and the tooltip appearing, as a click on the control itself
  can do, the old text was drawn anyway and stayed until the next hover.
  Every tooltip in the app now cancels its pending show when its text empties.
