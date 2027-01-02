- **The last stage of *Assign batch* no longer holds the whole batch in
  memory.** The stage that states each batch peak's identification level kept
  the records of all the batch's members until it had judged the last batch
  peak. On an 81-sample batch the backend worker running it grew to 2 GB, and
  a garbage collection stopped everything that worker was doing for up to a
  second. The stage now reads the members a part at a time: the worker stays
  under 0.8 GB, and the longest such stop is 0.2 s. The levels are the same,
  and the stage takes no longer.
