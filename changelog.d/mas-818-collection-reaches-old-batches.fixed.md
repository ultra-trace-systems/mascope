- **A collection a mode gains reaches its existing daily batches.** When an
  edit gave an ionization mode a calibrant or diagnostic collection where it
  had none, the daily batches made before the edit never got it: their
  re-match only swapped collections the mode had given them. A daily batch
  now records the mode version its collections stand at, and its re-match,
  or a file filed into it, attaches the new collection. One you took off
  under **Edit batch targets** stays off. Existing batches get the record
  from their samples' mode during the upgrade. A batch re-matched or
  re-calibrated after the edit, before the upgrade, reads as current and
  gains nothing: attach the collection under **Edit batch targets** (#3115).
