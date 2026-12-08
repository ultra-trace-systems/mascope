- **The assignment bench's batch arm no longer waits out the set's budget on a
  pass the server never ends.** A pass of the batch stages still running 60
  minutes after its launch leaves the set's batch arm off the card as
  `stalled`, "the pass of its batch did not end", and the control stands.
  Nothing more is launched on that batch in the run;
  `bench.py run --pass-limit-min` sets the limit.
