- **The calibration dialog follows another sample picked while it is open.**
  The dialog is not modal, so another row's calibration badge, its
  **Recalibrate** entry, or a click on a row could change the sample under
  it. The title then named the new sample while the fit, its statistics and
  its points stayed the first sample's, and no fit of the new one started.
  The dialog now drops the fit shown and fits the new sample on its own
  instrument defaults, as it does on opening, with one fit per change. An
  **Apply** refused because the fit was made for another sample now says so
  in the dialog, and a new fit of the sample starts.
