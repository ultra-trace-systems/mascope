- **A busy backend worker is no longer killed for being slow to answer.** A
  worker process that did not answer the backend's check for 5 seconds was
  killed and replaced, with nothing in the log. The requests it was serving
  failed, and an assignment run or a batch pass it was working on stayed
  *running* until the next restart. On a machine with more work than CPUs, a
  healthy worker can be silent for longer than that, most of all in the last
  stage of a batch pass. It now has 60 seconds, and a stop or another worker's
  replacement no longer waits for its answer. The log has a warning for every
  worker that is replaced, with the reason (#4431).
