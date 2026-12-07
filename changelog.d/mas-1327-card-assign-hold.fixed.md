- **The inspector's Assign sample waits while the sample's run is in
  flight.** On a sample with no run of its own, the card's **Assign
  sample** stayed enabled while the sample's first run was queued, running
  or importing, and a click opened the run configuration only for the
  server to refuse the run as busy. It now waits as the bar's button does,
  with the same reason on hover, and while a launch is on its way.
