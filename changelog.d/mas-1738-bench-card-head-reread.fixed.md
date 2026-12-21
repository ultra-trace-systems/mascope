- **A queued bench card names the PR's head as it is when the card is posted.**
  `bench.py run <branch> --post <pr>` read the PR once, before it waited for
  the bench, and the card compared the benched commit with that head hours
  later. A branch amended during the wait got a card that said it was not
  on the PR's head when it was, and a head pushed during the run got one
  that said it was. The run now reads the PR again just before it writes
  the card or a failure.
