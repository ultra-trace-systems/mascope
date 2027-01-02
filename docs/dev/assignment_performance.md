# Assignment performance: folding a sample in and assigning a batch

- **Status:** building
- **As of:** 2027-01-02
- **Tracked in:** [Assignment speed and fold-in](https://linear.app/ultra-trace/project/assignment-speed-and-fold-in-7a4f821da666)
  (Linear, P-MAS-28 since 2026-12-14, before that the Assignment quality plan;
  MAS-1179 the first measurement, MAS-1199 the second, on
  develop after MAS-1172, and the third, after MAS-1346 (#3697); MAS-1917
  the fourth, section 2.2; MAS-1363
  the grid's rivals in the batch steps, section 5.2; MAS-1929 what a pass
  rewrites in the batch peaks' records, section 10; MAS-1931 a fillfactor
  for the members' table, section 10.2; the
  fold-in design was the Decision
  MAS-1187, decided 2026-11-24, and is section 8, MAS-1224, with its steps
  MAS-1231 to MAS-1233 and the Decision MAS-1230 on its defaults; the
  findings are GitHub issues, section 6)
- **What:** What peak assignment's two uses cost on the demo's largest batch, where the
  time goes down to the functions, what one arrival changes, and the design for
  folding samples in during continuous acquisition: a light fold on arrival and
  a pass of the batch stages deferred.

## 1. The two uses

Assignment is used two ways, and they ask different things of its speed.

1. **Fold-in, during continuous acquisition.** A sample arrives, ingest folds
   it into a batch that already has its batch peaks and decisions, and the
   batch stages bring the batch back to consistent. It has to finish before
   the next sample arrives, and must not grow without bound as the batch
   grows. **The bar (the owner, 2026-11-23): one sample folded in, everything
   included, in 20 s is the goal and 30 s is acceptable.**
2. **Whole batch, retrospectively.** The user presses **Assign batch** and
   comes back when it is done. Minutes are acceptable; it has to finish, show
   progress and scale sanely with the batch. No bar: faster is better.

What "everything included" means today: ingest folds the sample without a
run (`service.auto_assign_sample_peaks` -> `batch_fold.fold_sample_peaks_without_run`,
the default `peak_assignment_ingest_ledger = "batch"`). The fold marks every
batch stage stale (`batch_staleness.mark_every_stage_stale`), so the batch is
consistent again only after a pass of all nine stages
(`batch_stages.assign_batch`). Nothing starts that pass on its own today:
the user presses **Assign batch**, or the batch stays stale.

## 2. Method

`tooling/assignment_perf/perf.py` (its README has the recipe) runs both uses
in one process with the backend's code, against a copy of the public demo
dataset, on the demo's largest batch: the uronium batch, 81 samples. A batch
of N is its first N samples in acquisition order; the others wait in a
holding batch, and an arrival moves the next one in.

- **Whole batch at N:** `assign_batch(fold="always")` on a copy with nothing
  assigned: every sample folded without a run, then the nine stages.
- **Fold-in at N:** on the copy the whole batch left, the sample N+1 arrives
  as ingest folds it, then the pass that brings the batch back to
  consistent (`assign_batch()`, which runs from the first stale stage, here
  every stage).
- **Arrivals:** from a batch of 4 made consistent, arrivals one after
  another. In the first measurement, in three copies: a pass after every
  arrival (5 arrivals), after every 5th and after the 16th (16 arrivals);
  and in a fourth, 47 arrivals with the fold alone. The box's load cut the
  first and the last short. In the second and again in the third, 36
  arrivals up to N = 40 in six copies: a pass after every arrival, after every 5th, 10th and 20th
  arrival and after the last, and a single pass after the 36th in two
  copies (section 7.3).

Per step, stage, judging and pipeline stage it records the wall time, the
CPU time beside it (CPU over wall is the cores busy), the SQL time and
statement count with the reads that repeat an earlier read of the same
span, and the process's peak memory. A py-spy profile (`profile_report.py`)
names the functions: of each second run in the first measurement, of the
curve's runs in the second and the third.

**Four measurements.** The first (MAS-1179, 2026-11-23) on develop at
`0ffcef511`; the second (MAS-1199, 2026-11-27 and 28) on develop at
`7e7a8f8dc`, the timing script's own commit on top of it (`55eb0f231`)
for the curve; the third (MAS-1199, 2026-11-30) on develop at `7e778f53f`,
once MAS-1346 (#3697) had merged, with the same script run from outside the
build. Every build ran on a copy of the same demo env, migrated to
that build's schema. The env holds the twelve compound reference lists the
demo ships with (783 compounds, every list active) and no spectral library:
the lists are what a fold and a first judging read of the reference
sources (MAS-1274, MAS-1282). The fourth (MAS-1917, 2027-01-02) runs
three builds side by side, `7e778f53f`, `faf1fba94` and develop at
`a2c119542`, at N = 4 and 20, to say what the rules added since the third
cost; it is in 2.2 alone. Sections 3 to 5 are the third measurement's,
and 3 and 4 have the earlier totals beside it. 2.2 says what changed from
one to the next, and 2.3 whether the work stayed the same. The second
measurement's tables are in this file's history.

**The box.** The agent box, 12 cores (24 threads), shared with other
workers. Above 12, two runs share a core, and every number is higher than
on an idle box: develop's whole pass at N = 4 took 126 s at load 1 and
185 s at load 17, its CPU time rising with it. The first measurement's runs
went side by side, at a load of 7 to 47. The second's curve and builds ran
one after the other, each in an env of its own; the arrivals ran beside
them, and the assignment bench and other workers' tests came and went, so
the load was 4 to 25 and once higher. The third's builds, curve and
arrivals ran side by side, in one to five lanes: each lane ran one run
after the other, and the curve's lane finished with at most the
pass-per-arrival sequence and the crossing beside it. Other workers' tests
took the load to 17 to 41 at times, and it was 4 to 12 otherwise. Each
table gives its runs' load at the start.
Shares, ratios and growth with N hold either way; seconds are upper bounds.

### 2.1 Repeat agreement, per step

The bar: two runs in a row agree within 10 % per step. In the first
measurement two pairs were run one after the other at N = 4, each fold-in
in its own copy of the same consistent batch, and both meet it:

| pair | build | load | arrival fold | pass | stages over 2 s | ledgers |
| -- | -- | -- | -- | -- | -- | -- |
| the reviewer's, round 1 | the branch's base then | 15, 12 | 18.1 / 17.9 s (0.9 %) | 263.3 / 262.8 s (0.2 %) | all within 6 % | 0 members differ |
| round 2 | develop of round 2 | 10, 7 | 9.2 / 8.7 s (4.5 %) | 99.6 / 97.0 s (2.6 %) | all within 3.7 % | 0 members differ |

The first measurement's curve ran its pairs side by side instead, two copies at once
under different loads, the second under py-spy. Their totals agree within
0.2 to 7 %, but per step they miss the bar where the load moved between
them:

| pair, side by side | load | arrival fold | pass | stages over 2 s and over 10 % apart |
| -- | -- | -- | -- | -- |
| fold-in, N = 4 | 12, 24 | 16.9 / 21.3 s (20.5 %) | 5.8 % | series 14 %, co-variation 40 % |
| fold-in, N = 20 | 47, 40 | 26.7 / 28.2 s (5.2 %) | 2.4 % | five of the cheap ones (water ladders, known species, co-variation, ratio stability, checks), 12 to 35 % |
| fold-in, N = 40 | 26, 17 | 25.6 / 23.2 s (9.5 %) | 3.8 % | known species 24 %, series 12 %, two cheap ones |
| fold-in, N = 80 | 10, 19 | 17.5 / 26.5 s (34 %) | 2.3 % | known species 33 %, three cheap ones |
| whole, N = 4 | 7, 14 | - | 34.6 % | every costly stage, 21 to 50 % |
| whole, N = 20 | 12, 15 | - | 4.7 % | fold 23 %, known species 20 %, co-variation 22 % |
| whole, N = 40 | 12, 15 | - | 0.3 % | fold 14 %, known species 21 %, series 10 %, five cheap ones |
| whole, N = 80 | 13, 15 | - | 0.2 % | four cheap ones, 17 to 42 % |

So the script repeats to within a few per cent when the box's load holds.
The side-by-side pairs' per-step spread is the load's, and it is largest on
the short steps: the arrival fold, and stages of a few seconds. The
fold-in's ranking in section 6 rests on the pass, which agrees within 6 %
in every pair; the arrival fold is quoted as its range, 17 to 28 s.

The two pairs of the first measurement ran on newer builds than its
`0ffcef511`: the reviewer's on that branch's base, `e5e807efb`, which does
not have MAS-1172 (#3483), and round 2 on `945e9f000`, which has it and
three more changes. Their 263 s and 100 s are 2.6 times apart, but under
loads of 12 to 15 and 7 to 10; under a like load the same two builds are
1.9 times apart (2.2). The second measurement's pairs:

| pair | build | load: whole, fold-in | arrival fold | fold-in's pass | whole pass | ledgers |
| -- | -- | -- | -- | -- | -- | -- |
| steady, back to back | develop `7e7a8f8dc`, the script's `55eb0f231` | 6, 10 and 9, 7 | 7.1 / 6.9 s (3.5 %) | 95.6 / 93.2 s (2.6 %), stages within 5 % | 132.9 / 134.0 s (0.8 %), stages within 3 % | 15 and 19 members differ, all in the records |
| the ends of the chain of 2.2 | develop `7e7a8f8dc` | 7, 11 and 10, 14 | 6.8 / 8.8 s (30 %) | 92.6 / 104.2 s (12.5 %), the series 14 % | 134.3 / 150.2 s (11.9 %), the series 28 % | 29 and 32 members differ, all in the records |
| the curve's first two | develop `7e7a8f8dc` | 1, 17 and 4, 20 | 7.8 / 9.0 s (16 %) | 125.3 / 115.9 s (8.1 %), the search 16 % | 126.4 / 185.3 s (47 %), the search 60 % | 17 and 0 members differ, all in the records |

The pair run back to back at a steady load meets the bar of 10 % per
step, with 3.5 % on the arrival's fold and under 3 % on the passes. The
other two pairs miss it where the load moved between their runs: by 4 in
the chain's, by 16 in the curve's first, which ran as other workers'
tests started. The ledgers of every pair differ in 0 to 32 members of
6,694 and 8,363, all in the records: the floor of 7.1 holds on develop.

The third measurement's pairs. The two at N = 4 ran back to back on
develop at `7e778f53f`; the two at N = 20 are the repeats of the
before-and-after comparison in 2.2, about 50 minutes apart. Other lanes
ran beside all of them. The stages in the table are those over 2 s; the
whole pass's own fold and known species are two of them:

| pair | load: whole, fold-in | arrival fold | fold-in's pass | whole pass | ledgers |
| -- | -- | -- | -- | -- | -- |
| N = 4, the first | 7, 14 and 8, 8 | 7.3 / 7.3 s (0.8 %) | 96.8 / 88.3 s (9.6 %), isotope lines 47 %, series 24 % | 128.2 / 131.0 s (2.2 %), stages within 5 % | 20 and 19 members differ, all in the records |
| N = 4, the second | 6, 7 and 9, 7 | 7.0 / 7.1 s (1.1 %) | 84.6 / 88.3 s (4.4 %), stages within 6 % | 126.1 / 127.1 s (0.8 %), stages within 4 % | 26 and 28 members differ, all in the records |
| N = 20, before #3697 (`3ca87c921`) | 10, 11 and 6, 8 | 7.7 / 8.1 s (5.7 %) | 491.3 / 480.1 s (2.3 %), series 12 %, co-variation 17 %, ratio stability, checks and blends 104 to 147 % | 734.5 / 763.6 s (4.0 %), stages within 10 % | 172 and 201 members differ, all in the records |
| N = 20, develop | 41, 25 and 7, 8 | 7.7 / 7.7 s (0.5 %) | 326.6 / 323.6 s (0.9 %), stages within 2 % | 605.6 / 633.6 s (4.6 %), fold 13 %, known species 21 %, the others within 10 % | 133 and 161 members differ, all in the records |

The arrival fold, the fold-in's pass and the whole pass meet the bar of
10 % in all four pairs. Three of the eight comparisons of a pass miss it
on stages over 2 s:

- **The first N = 4 pair's fold-in**, on the isotope lines and the series.
  The load reached 17 while its first run was in them. So the pair was run
  again, and the second pair meets the bar on every stage over 2 s.
- **The fold-in before #3697 at N = 20**, on the series (158.9 / 141.8 s),
  co-variation (4.4 / 3.8 s), ratio stability (2.1 / 1.1 s), the checks
  (3.3 / 1.5 s) and the blends (2.6 / 1.0 s). They are the pass's last
  stages but the batch level, and the first run was the slower on all
  five: the load stood at 39 at its end, and at 25 at the second's.
- **Develop's whole pass at N = 20**, on the fold (84.6 / 74.9 s) and known
  species (73.9 / 89.2 s). The fold comes first, and the run that started
  at the higher load (41, against 25) was the slower on it. Known species
  was slower in the other run, and the loads at the start and the end do
  not say why.

Neither N = 20 pair was run again. 2.2 compares the builds on their
passes, which agree within 5 % in both pairs.

### 2.2 What changed between the measurements

**From the first to the second.**

Each build below ran whole and fold-in at N = 4 in an env of its own, one
after the other; develop ran first and last, so the two develop rows show
how far the load moved over the chain. Between two rows, a step under
about 10 % is within what the load moves (2.1). A row named "before" is
the commit just before the change below it, so the step between the two
is that change's alone. Between other rows lie other commits, fixes and
features among them.

| build | the change | load | whole pass | fold-in: fold, pass |
| -- | -- | -- | -- | -- |
| `0ffcef511` | the first measurement | 11, 13 | 343 s | 14.0 s, 218 s |
| `e5e807efb` | round 1's base, 36 changes later | 6, 5 | 313 s | 13.5 s, 216 s |
| `a3ea8b968` | MAS-1172: the election without pandas per peak | 8, 5 | 266 s | 8.8 s, 179 s |
| `1f522d513` | MAS-1172: a pass reads a sample's inputs and envelopes once | 7, 10 | 144 s | 8.9 s, 117 s |
| `945e9f000` | round 2: two changes to the app's settings dialog | 14, 11 | 159 s | 14.2 s, 114 s |
| `791bfeed1` | two fixes: each batch member keeps its own target | 15 | 180 s | - |
| `4da8d0fc8` | before MAS-1144's change | 15 | 174 s | - |
| `6bdbb3d2a` | MAS-1144: an isotope-line record stands on the ion, a change of decisions (2.3) | 20 | 196 s | - |
| `a42c085ba` | before MAS-1072 | 34, 21 | 202 s | 12.4 s, 137 s |
| `064f55564` | MAS-1072: one tie rule | 18, 21 | 192 s | 10.8 s, 130 s |
| `dacd01feb` | MAS-1072: one rival set per peak | 10, 12 | 214 s | 14.0 s, 139 s |
| `0d8e414ec` | MAS-1072: the rival frames read off their columns | 13, 17 | 179 s | 10.4 s, 119 s |
| `74225768b` | before MAS-1189 | 19, 12 | 165 s | 11.4 s, 114 s |
| `a86c59e8e` | MAS-1189 (#3505): the search leaves out a peak it searched in vain | 10, 8 | 148 s | 8.9 s, 93 s |
| `f857da9cf` | before MAS-1190 | 7, 6 | 147 s | 8.5 s, 108 s |
| `2ac1a3842` | MAS-1190 (#3506): `resolve_lines` without reading each line alone | 11, 21 | 146 s | 18.1 s, 88 s |
| `c6387bf1c` | before MAS-1274 | 14, 25 | 163 s | 10.3 s, 94 s |
| `d95b376db` | MAS-1274: the lists' ions, not their lines, where nothing matches them | 15, 15 | 124 s | 8.9 s, 74 s |
| `e98786650` | MAS-1274: group only the ions a claim can take | 13, 8 | 116 s | 8.2 s, 71 s |
| `496e19738` | before MAS-1282 | 14, 8 | 109 s | 8.1 s, 66 s |
| `66ecd2d15` | MAS-1282: Stage A resolves only the reference ions that can reach a peak | 11, 7 | 108 s | 6.7 s, 65 s |
| `4a336df46` | before MAS-1045's fix | 15, 15 | 128 s | 8.9 s, 80 s |
| `d294f9726` | MAS-1045 (#3347): a measured batch decision weighs its rivals as a run does | 7, 4 | 168 s | 6.7 s, 108 s |
| `a142cd7bc` | MAS-1045: the grid's answer kept through a pass | 5, 6 | 128 s | 6.8 s, 105 s |
| `7e7a8f8dc` | develop, first and last in the chain | 7, 10 and 11, 14 | 134 s, 150 s | 6.8 s, 93 s and 8.8 s, 104 s |

**What made round 2 faster.** MAS-1172, both of its commits, and nothing
else: the fold-in's pass went from 216 to 117 s and the whole pass from
313 to 144 s under like load. The election without pandas per peak
(`a3ea8b968`) took 37 s off the fold-in's pass and halved the arrival's
fold (13.5 to 8.8 s); reading a sample's inputs and envelopes once per pass
(`1f522d513`) took 62 s more, and 122 s off the whole pass. Round 2's
two other changes are in the app's settings dialog and moved nothing. The
2.6 times of the brief was 1.9 times and the load: round 1 ran at 12 to
15, round 2 at 7 to 10.

**What each change since took off, at N = 4** (the fold-in's pass, then the
whole pass):

- MAS-1186 (#3500) built nothing: no two demo samples share a
  resolving-power function, so a first judging had nothing to share.
- From round 2 to MAS-1072's perf commit the passes rose to 130 to 139 s
  and 180 to 214 s and came back to 119 s and 179 s with it, while the
  load went from 11 to 34 and back. These steps are not told apart from
  the load; together, round 2 to `0d8e414ec` moved the fold-in's pass 5 s
  and the whole pass 20 s.
- MAS-1189 (#3505) took 21 s off the fold-in's pass and nothing off the
  whole pass, as expected: a pass from nothing has searched nothing before.
- MAS-1190 (#3506) took 20 s off the fold-in's pass; the whole pass moved
  less than the load does.
- MAS-1274 (#3631) took 23 s and 47 s: with the lists loaded, a fold and a
  judging read the lists' ions without resolving their lines.
- MAS-1282 moved nothing measurable at N = 4: after MAS-1274, few
  reference ions are resolved at all.
- MAS-1045's fix (#3347) added 28 to 43 s and 40 to 60 s: the batch's
  judging now asks the formula grid for the rivals of every reading it
  elects (`given_rivals.given_readings_rivals`). Its second commit kept the
  grid's answer through a pass and took back 3 s and 40 s.
- So, from `0ffcef511` to develop: the fold-in's pass 218 s to 93 to
  104 s (2.1 to 2.3 times faster), the arrival's fold 14 s to 7 to 9 s,
  and the whole pass 343 s to 134 to 150 s (2.3 to 2.6 times).

**At N = 20**, before and after each change from round 2 on, one build
after the other in an env of its own:

| build | the change | load: whole, fold-in | whole pass | fold-in: fold, pass | the fold-in's ledger against the row before: members (tiers, formulas) |
| -- | -- | -- | -- | -- | -- |
| `0ffcef511` | the first measurement | 12, 47 | 2,753 s | 26.7 s, 1,333 s |  |
| `945e9f000` | round 2: has MAS-1172 | 16, 22 | 805 s | 13.5 s, 558 s | 124 (0 tiers, 0 formulas) |
| `74225768b` | before MAS-1189 | 18, 18 | 947 s | 13.4 s, 460 s | 781 (449 tiers, 315 formulas) |
| `a86c59e8e` | MAS-1189 (#3505) | 16, 18 | 819 s | 11.0 s, 406 s | 101 (0 tiers, 0 formulas) |
| `f857da9cf` | before MAS-1190 | 1, 8 | 690 s | 9.9 s, 350 s | 180 (0 tiers, 0 formulas) |
| `2ac1a3842` | MAS-1190 (#3506) | 21, 7 | 576 s | 8.7 s, 272 s | 144 (0 tiers, 0 formulas) |
| `c6387bf1c` | before MAS-1274 | 4, 4 | 548 s | 8.6 s, 273 s | 135 (51 tiers, 0 formulas) |
| `e98786650` | MAS-1274, both commits | 5, 5 | 499 s | 8.5 s, 217 s | 134 (0 tiers, 0 formulas) |
| `4a336df46` | before MAS-1045's fix | 9, 9 | 487 s | 8.1 s, 225 s | 128 (0 tiers, 0 formulas) |
| `d294f9726` | MAS-1045 (#3347): a measured batch decision weighs its rivals as a run does | 5, 4 | 829 s | 7.4 s, 393 s | 132 (0 tiers, 0 formulas) |
| `a142cd7bc` | MAS-1045: the grid's answer kept through a pass | 9, 8 | 639 s | 7.8 s, 378 s | 181 (0 tiers, 0 formulas) |
| `7e7a8f8dc` | develop, at the chain's load | 7, 9 | 658 s | 8.0 s, 381 s | 142 (0 tiers, 0 formulas) |

The first measurement's runs ran at a load of 12 to 47, round 2 to
MAS-1189 at 16 to 22, the rest at 1 to 9 but for one whole pass at 21.
Against the build just before it, at N = 20:

- **MAS-1189** took 54 s off the fold-in's pass (460 to 406 s) and 128 s
  off the whole pass (947 to 819 s), where the search runs over each
  sample twice (40 searches at N = 20).
- **MAS-1190** took 78 s off the fold-in's pass (350 to 272 s, 22 %) and
  114 s off the whole pass, the second of them at a load of 21.
- **MAS-1274** took 56 s and 49 s (273 to 217 s, 548 to 499 s).
- **MAS-1045's fix** added 168 s to the fold-in's pass (225 to 393 s,
  75 %) and 342 s to the whole pass (487 to 829 s, 70 %). Its second
  commit took back 15 s and 190 s.
- **Develop** at the chain's load: 381 s and 658 s. The curve's run at a
  load of 19 to 22 took 525 s and 769 s: at N = 20 the load alone moves a
  pass by a third.
- **From `0ffcef511` to develop**, at N = 20: the fold-in's pass from
  1,333 s to 381 s (3.5 times faster) and the whole pass from 2,753 s to
  658 s (4.2 times), most of it MAS-1172's; MAS-1045's fix gave back about
  150 s of each.

**From the second to the third.** 30 commits, from `7e7a8f8dc` to
`7e778f53f`. Three of their changes can move what a pass costs or
decides: MAS-1111 (one
formula-shape table, #3599), MAS-1250 (a row only the target library
names, #3732) and MAS-1346 (the grid's rivals asked only where they can
move a tier, #3697). The rest are the app's pages, what the routes serve,
tests and refactors. The builds
around each ran again, beside one of `7e7a8f8dc`, each in an env of its
own cloned from the same base. Two lanes of them ran at once, with the
arrivals beside them.

| N | build | the change | load: whole, fold-in | whole pass (CPU) | fold-in: fold, pass (CPU) | judged again in the fold-in's search |
| -- | -- | -- | -- | -- | -- | -- |
| 4 | `7e7a8f8dc` | the second measurement's build | 9, 8 | 136 s (189 s) | 7.0 s, 95 s (134 s) | 3 |
| 4 | `410df8fc3` | MAS-1111 | 9, 10 | 148 s (207 s) | 7.5 s, 108 s (148 s) | 5 |
| 4 | `84f815e03` | before MAS-1250 | 8, 8 | 146 s (204 s) | 7.2 s, 108 s (150 s) | 5 |
| 4 | `a9131e6a2` | MAS-1250 | 8, 17 | 158 s (214 s) | 7.8 s, 111 s (154 s) | 5 |
| 4 | `3ca87c921` | before #3697's speed change | 8, 10 | 146 s (205 s) | 7.0 s, 108 s (148 s) | 5 |
| 4 | `7e778f53f` | MAS-1346 (#3697), two pairs | 6 to 14, 7 to 9 | 126 to 131 s (155 to 160 s) | 7.0 to 7.3 s, 85 to 97 s (93 to 102 s) | 5 |
| 20 | `7e7a8f8dc` | the second measurement's build | 8, 10 | 781 s (989 s) | 8.6 s, 381 s (552 s) | 11 |
| 20 | `410df8fc3` | MAS-1111 | 9, 12 | 847 s (1,078 s) | 8.3 s, 445 s (627 s) | 21 |
| 20 | `3ca87c921` | before #3697's speed change, two runs | 10, 11 and 6, 8 | 735, 764 s (1,006, 1,038 s) | 7.7, 8.1 s; 491, 480 s (640, 618 s) | 21 |
| 20 | `7e778f53f` | MAS-1346 (#3697), two runs | 41, 25 and 7, 8 | 606, 634 s (707, 725 s) | 7.7, 7.7 s; 327, 324 s (377, 375 s) | 21 |

- **MAS-1346 (#3697)** took a third off the fold-in's pass at N = 20
  (480 to 491 s down to 324 to 327 s) and 17 % off the whole pass
  (735 to 764 s down to 606 to 634 s), though develop's whole passes started
  at the higher load. Their CPU time fell more, by 39 to 41 % and by 30 %,
  and the cores a pass keeps busy fell with it, from 1.3 to 1.4 down to
  1.14 to 1.17. The work it cut, the grid's scoring, was what ran on more
  than one core. At N = 4 it took 10 to 14 % off the whole pass and 10 to
  21 % off the fold-in's.
- **MAS-1111 gave some of it back.** The fold-in's pass rose from 381 to
  445 s at N = 20 (17 %, its CPU time 14 %) and from 95 to 108 s at N = 4.
  The whole pass rose by 8 to 9 % at both, its CPU time by 9 to 10 %. Where
  its new decisions move members, the fold-in's search stage judges more
  samples again: 21 in place of 11 at N = 20, and 5 in place of 3 at
  N = 4. On #3599's own bench card, with the decoy arms, a set took 1.2 to
  1.6 times as long, under its brief's line of 2.
- **MAS-1250** moved nothing beyond the load, which rose to 17 as its
  whole pass ended. The build before #3697, which has it, reads 146 s and
  108 s, as the build before MAS-1250 does.
- **Together**, from the second measurement's build to develop, at the
  table's loads: the fold-in's pass at N = 20 fell from 381 s to 324 to 327 s
  (14 to 15 %, its CPU time 32 %), and the whole pass from 781 s to 606
  to 634 s (19 to 22 %, its CPU time 27 to 29 %). At N = 4 the fold-in's
  pass reads 85 to 97 s against 95 s, and the whole pass 126 to 131 s
  against 136 s.

**From the third to the fourth** (MAS-1917). 648 commits, from `7e778f53f`
to develop at `a2c119542`. Between them lies `faf1fba94`, which #4269
measured 13 to 17 % slower than the third measurement's build. The three
builds ran side by side, three rounds, each from a `git archive` copy of its
commit in an env of its own at its own schema. Every run was under py-spy.
The fastest round is in bold, and the other tables read that one. Where a
cell holds three numbers, they are `7e778f53f` / `faf1fba94` / `a2c119542`.

| N | use | build | load at the start | wall, each run | CPU | SQL | statements |
| -- | -- | -- | -- | -- | -- | -- | -- |
| 4 | whole pass | `7e778f53f` | 25, 14, 124 | 176, **175**, 346 s | 201 s | 7.7 s | 3,735 |
| 4 | whole pass | `faf1fba94` | 25, 14, 124 | **209**, 212, 452 s | 234 s | 11.4 s | 6,874 |
| 4 | whole pass | `a2c119542` | 25, 14, 124 | 181, **177**, 356 s | 199 s | 10.7 s | 7,011 |
| 4 | fold-in: arrival, then its pass | `7e778f53f` | 17, 40, 112 | 9.9 + 125, **9.4 + 117**, 16.9 + 290 s | 125 s | 9.6 s | 2,811 |
| 4 | fold-in: arrival, then its pass | `faf1fba94` | 17, 40, 112 | 9.1 + 156, **8.7 + 141**, 16.1 + 359 s | 147 s | 16.4 s | 3,469 |
| 4 | fold-in: arrival, then its pass | `a2c119542` | 17, 40, 112 | 9.6 + 139, **8.7 + 126**, 16.4 + 323 s | 130 s | 15.7 s | 3,334 |
| 20 | whole pass | `7e778f53f` | 24, 18, 100 | **843**, 1,046, 1,481 s | 944 s | 27.8 s | 13,492 |
| 20 | whole pass | `faf1fba94` | 24, 18, 100 | **1,012**, 1,309, 1,711 s | 1,112 s | 35.2 s | 28,816 |
| 20 | whole pass | `a2c119542` | 24, 18, 100 | **831**, 1,026, 1,469 s | 902 s | 36.4 s | 28,633 |

Other workers' runs made the load, and it moved between the rounds: compare
the builds within a round, not the rounds.

- **A whole pass is as fast as at the third measurement again**: 177 s
  against 175 s at N = 4, and 831 s against 843 s at N = 20. `faf1fba94`
  was 19 % and 20 % slower. The fold-in's pass is still 8 % slower than
  the third's, where `faf1fba94` was 21 %.
- **Two changes took it back.** MAS-1363 (`0f72cc2d0`) lets a stage's
  propagation measure through the pass's store: at N = 20 the judging after
  the search fell from 250 to 122 s. MAS-1915 (`d1366eecb`) keeps an ion's
  fine structure for the pass: `predict_isotopes` fell from 68 to 15 s.
- **The rules added since the third measurement still cost what they did.**
  The judging after the isotope lines shows it best, as it measures no
  reading again. Its 20 samples at N = 20 took 57 / 76 / 82 s, of which the
  caps 14 / 23 / 25 s and the level 1 / 6 / 7 s.

Where the seconds are, by function. "Price of a rule" names the commit that
added the work on purpose:

| function, inclusive | N = 4 | N = 20 | what it is |
| -- | -- | -- | -- |
| `seeded_scoring.build_seeded_isotopes_df` | 18.9 / 28.0 / 17.3 s | 92.8 / 143.7 / 78.6 s | price of a rule: `77d379021` |
| `target_ions_compute.generate_target_ions_from_composition` | 21.3 / 28.9 / 18.5 s | 90.9 / 137.8 / 75.8 s | price of a rule: `77d379021` |
| `target_ions_compute.group_target_isotopes` | 7.0 / 13.2 / 10.3 s | 36.5 / 68.1 / 42.9 s | price of a rule: `77d379021` |
| `target_ions_compute._resolved_target_lines` | 10.1 / 15.7 / 11.9 s | 50.1 / 81.4 / 51.8 s | price of a rule: `77d379021` |
| `judging_loop.Judging.cap` | 23.6 / 22.8 / 19.9 s | 118.5 / 129.7 / 103.2 s | price of rules: `77d379021`, `9e58629b8` |
| `line_model.resolve_lines`, all callers | 24.3 / 30.1 / 23.3 s | 127.8 / 158.1 / 99.8 s | price of a rule: `77d379021` |
| `stage_elect._elect_given` | 5.3 / 4.0 / 5.4 s | 29.1 / 26.7 / 27.9 s | no new cost: moved from `pipeline.py` (`fa3375b9f`) |
| `list_election.record_same_ion_readings` | 3.9 / 2.4 / 3.2 s | 19.6 / 18.4 / 19.9 s | no new cost: moved from `engine.py` (`becc61617`) |
| the event loop's thread | 21.7 / 32.0 / 29.4 s | 94.9 / 126.3 / 149.5 s | price of rules: `77d379021`, `2ea21f355`; and the pass's store read back, `0f72cc2d0` |
| `absent_line.ask_absent_line` | 6.8 / 5.8 / 8.9 s | 33.4 / 39.7 / 46.8 s | price of rules: `9e58629b8`, `a78eb64f4`; and the row below |
| of it `line_model.line_detectable` | 5.0 / 3.3 / 5.9 s | 25.1 / 21.8 / 29.4 s | **unexplained**: as many calls in every build, #4451 |
| of it `line_facts._line_entry` (new) | 0.0 / 0.0 / 0.6 s | 0.0 / 0.0 / 4.5 s | price of a rule, `a78eb64f4`, at more than it needs: #4451 |
| `kept_measurement.score_kept` | 3.4 / 4.2 / 5.2 s | 17.1 / 26.4 / 33.4 s | price of a rule, `77d379021`, and the store, `0f72cc2d0` |
| `split_facts.record_splits` (new) | 0.0 / 1.2 / 1.8 s | 0.0 / 6.7 / 9.2 s | price of a rule: `ee37805e8` |
| `name_universe.record_name_universe` (new) | 0.0 / 0.9 / 0.7 s | 0.0 / 6.9 / 5.3 s | price of a rule: `0a7af3823` |
| `fluorine_facts.record_fluorine_facts` (new) | 0.0 / 0.5 / 0.4 s | 0.0 / 3.6 / 3.2 s | price of a rule: `093efa545` |
| `peak_facts.record_formula_structures` (new) | 0.0 / 1.9 / 1.2 s | 0.0 / 2.5 / 1.9 s | price of a rule: `93e0dc64f` |
| `shared_lines.mark_shared_lines` (new) | 0.0 / 0.2 / 0.4 s | 0.0 / 3.6 / 2.3 s | price of a rule: `3450dd793` |
| the batch's vetoes, windows and route facts (new) | 0.0 / 1.4 / 1.0 s | 0.0 / 3.5 / 4.8 s | price of rules: `bb094ef9a`, `55f65d2a6`, `f14a76709` |
| `batch_rejudge.write_level` (new) | 0.0 / 0.5 / 0.8 s | 0.0 / 3.2 / 3.4 s | price of a rule, `2ea21f355`, at more than it needs: #4450 |
| busy time, all threads | 144.7 / 170.7 / 146.8 s | 686.1 / 816.3 / 666.7 s |  |

- **The seeded measurement got more to do, and one commit is why.** At N = 4
  a pass asks for a compound's target ions 9,307 times on the parent of
  `77d379021` and 14,591 times on it, as on `faf1fba94`: a rival set now
  holds every formula the search scored. At N = 20 the ions whose lines are
  grouped went from 60,627 to 90,383, and each has a third more lines. That
  is the doubling of `group_target_isotopes`. On develop they are 57,428
  again, as a pass measures fewer readings twice (MAS-1363).
- **One row is unexplained.** `line_detectable` is called as often in every
  build, 3.40 / 3.48 / 3.47 million times at N = 20, and still takes the most
  seconds on develop, in all three rounds. It asks a pattern line by
  line, and one call per row would cost a tenth: #4451.
  `_line_entry` beside it is a rule's price, paid for lines the record then
  leaves out, and in the same issue.
- **Two rows of #4269 were moved code, not new work.** `_elect_given` and
  `record_same_ion_readings` ran in the third measurement's build too, in
  `pipeline.py` and `engine.py`, for the same seconds.
- **The doubled statement count is one write.** At N = 20 a pass sends
  13,492 / 28,816 / 28,633 statements, and about 13,500 of the added ones set
  a batch member's level. Since `2ea21f355` a judging keeps the level on the
  members no run stands behind. The ORM sends rows together only while
  consecutive ones change the same columns, and some members change four and
  some two: 13,500 statements carry 35,495 rows. That is 4.4 s of
  SQL at N = 20. The same write builds a set of the sample's readings again
  for every member, 3.4 s on the event loop. The level is the price of a
  rule, and the statements and the set are not: #4450.
- **The fold-in's SQL time rose from 9.6 to 15.7 s**, and half of that is
  reading whole `batch_peak` rows: 3.6 to 6.5 s, for 83 and 85 reads. A row's
  `provenance` grew from 1.7 to 3.2 kB of text, with the isotope vetoes
  (`bb094ef9a`), the route fact (`f14a76709`) and the calibrated window
  (`55f65d2a6`). #4415 would read fewer columns.

**What a pass still predicts twice**, the three places of #4268, counted with
`repeats.py` in runs of their own. "Worked out again" is a call whose answer
the pass already had and did not use; its seconds are their share of the
function's:

| N, use | place | calls | distinct questions | worked out again | their seconds |
| -- | -- | -- | -- | -- | -- |
| 4, whole | target ions | 9,307 / 14,600 / 11,175 | 5,442 / 8,090 / 7,411 | 2,847 / 5,514 / 3,046 | 12 % / 28 % / 19 % |
| 4, whole | the finder's envelope | 11,578 / 11,591 / 9,716 | 6,376 / 6,376 / 6,376 | 4,661 / 4,736 / 2,648 | 28 % / 33 % / 15 % |
| 4, whole | the rules' envelope | 77,930 / 78,170 / 78,170 | 5,449 / 5,450 / 5,450 | 6,666 / 6,468 / 2,634 | 43 % / 43 % / 31 % |
| 4, fold-in | target ions | 6,598 / 8,852 / 6,851 | 5,369 / 7,339 / 6,809 | 1,193 / 1,404 / 41 | 22 % / 8 % / 0 % |
| 4, fold-in | the finder's envelope | 4,995 / 5,015 / 4,494 | 4,458 / 4,462 / 4,462 | 521 / 522 / 30 | 11 % / 7 % / 1 % |
| 4, fold-in | the rules' envelope | 70,443 / 70,604 / 70,604 | 6,634 / 6,635 / 6,635 | 2,443 / 2,436 / 283 | 29 % / 24 % / 3 % |
| 20, whole | target ions | 40,413 / 68,505 / 43,478 | 22,666 / 39,790 / 37,056 | 17,555 / 28,410 / 6,327 | 33 % / 33 % / 9 % |
| 20, whole | the finder's envelope | 54,346 / 54,480 / 40,167 | 34,246 / 34,231 / 34,231 | 19,845 / 20,042 / 5,807 | 29 % / 31 % / 9 % |
| 20, whole | the rules' envelope | 423,891 / 429,617 / 429,617 | 29,050 / 29,058 / 29,058 | 34,259 / 34,462 / 9,969 | 50 % / 52 % / 28 % |

- **The same two changes already took most of it.** From `faf1fba94` to
  develop at N = 20, the calls worked out again fell from 28,410 to 6,327,
  from 20,042 to 5,807 and from 34,462 to 9,969. In the fold-in's pass
  hardly any are left.
- **What is left at N = 20**, taking those shares of the profile's seconds:
  about 7 s in the target ions (MAS-1916), 2 s in the finder's envelope
  (MAS-1927) and 10 s in the rules' envelope (MAS-1932), of 667 s busy.
- The target ions' distinct questions stay higher than the third
  measurement's, 37,056 against 22,666: that part is the wider rival sets',
  and no memo takes it back.

### 2.3 The same work

Every build of 2.2 ran the same stages, and judged the same samples in
each: in the whole pass at N = 4, 4 samples after each of known species,
the search, the isotope lines and the series; in the fold-in's pass, 3, 3
and 5. At N = 20 every build of the chain did the same: the whole pass
judged 18, 20, 20 and 20 samples, the fold-in's 11 in the search, 1 in the
isotope lines and 21 in the series. Develop runs one stage more, last: the
batch level (MAS-940), which judges nothing again.

The ledgers, member by member (the digest of 7.1), against the build
before:

- **Two identical passes** differ in 29 of 6,694 members at N = 4 (0.4 %,
  develop first and last in the chain, the whole pass) and 32 of 8,363 in
  the fold-in, all in the series and records: the floor.
- **Every perf change** stays within it: 9 to 38 members a step, all in
  the records. One other step moves 6 to 8 tiers beside its records: from
  MAS-1190 to the build before MAS-1274, which holds no perf change but
  fixes and features, the series' S/N 4 floor among them.
- **One change moves more: MAS-1144** (`6bdbb3d2a`, #3442), on purpose:
  the plan owner decided that an isotope-line record stands on the ion,
  so the series may take a proposal of the same ion through another
  mechanism. At N = 4 it moves 121 members of the whole pass against the
  build just before it (`4da8d0fc8`, whose own step moved 20), and 161 of
  the fold-in's from round 2 to the build before MAS-1072: 67 members a
  consensus tier from candidate to assigned, and 51 members, on 13 batch
  peaks, a consensus formula. Every one of the 13 keeps its ion and takes
  another neutral, the one the series proposed through another mechanism.
  That is a decision the change made, not the same work done differently,
  so it is no finding.
- **MAS-1072** (one rival set per peak, `064f55564` to `0d8e414ec`) moves
  7 to 23 members a commit, within the floor.
- **Develop against `0ffcef511`**, at N = 4: 124 members of the whole
  pass and 176 of the fold-in's, nearly all of them MAS-1144's.
- **At N = 20, 40 and 80 the pattern is the same, and the share no
  larger.** The whole pass's decisions but the records, which the first
  measurement's digest read differently, differ in 92 of 6,694 members at
  N = 4 (1.4 %), 543 of 36,632 at N = 20 (1.5 %), 1,063 of 72,463 at
  N = 40 (1.5 %) and 2,297 of 142,433 at N = 80 (1.6 %). The fold-in's,
  the whole digest, in 804 of 38,443 at N = 20 (2.1 %), 1,627 of 74,207 at
  N = 40 (2.2 %) and 3,356 of 144,160 at N = 80 (2.3 %). Every formula
  that moved, 299 to 1,233 members, is one of the same 21 or 22 pairs of
  formulas, each keeping its ion and taking another neutral; and most
  tiers that moved went from candidate to assigned. That is MAS-1144's
  decision. The chain at N = 20 (2.2) puts it in the same place as at
  N = 4: 781 members of the fold-in (449 tiers, 315 formulas) between round
  2 and the build before MAS-1189. Every other step at N = 20 moves 94 to
  181 members, 0.3 to 0.5 %, at the floor's 0.4 % (145 at N = 20, 7.1), all
  in the records but 47 to 51 tiers in the step to the build before
  MAS-1274, the one that moved 6 to 8 tiers at N = 4.
- **So, from the first measurement to the second, the batch stages do the
  same work**, but for MAS-1144's change of decisions, which the plan owner
  made: no finding, and no GitHub issue filed.

**From the second to the third**, each build against the row before it in
2.2's second table:

| N | step | whole pass: members that differ | fold-in: members that differ |
| -- | -- | -- | -- |
| 4 | `7e7a8f8dc` to MAS-1111 | 559 of 6,694 (8.4 %): 309 tiers, 368 formulas, 48 isotope lines | 710 of 8,363 (8.5 %): 407, 468, 64 |
| 4 | each later step, and each repeat | 13 to 31, all in the records | 16 to 38, all in the records |
| 20 | `7e7a8f8dc` to MAS-1111 | 3,159 of 36,632 (8.6 %): 1,677, 1,908, 220 | 3,321 of 38,443 (8.6 %): 1,797, 2,004, 229 |
| 20 | MAS-1111 to before #3697 | 144, all in the records | 130, all in the records |
| 20 | #3697, the two pairs of runs | 173 and 176, all in the records | 160 and 164, all in the records |
| 20 | two runs of one build | 133 and 172, all in the records | 161 and 201, all in the records |

- **#3697 changes no decision.** Its step moves as many records as two
  runs of one build do, and no tier, formula or isotope line, at N = 4 and
  at N = 20. It judges the same samples. That agrees with its own check:
  in the stored state of 144,160 members, nothing differed.
- **MAS-1111 moves 8.4 to 8.6 % of the members, and that is what was
  decided.** The owner's decisions are MAS-979 (one table, with no element
  ratio that refuses a formula), MAS-1280 and MAS-1285. At N = 4 its 368
  formula moves in the whole pass are 115 distinct changes. Of the 368
  members, 192 had no formula and now have one, 151 of them with sulfur;
  120 take another ion, and 56 keep their ion and take another neutral. At
  N = 20 the same split is 933 (733 with sulfur), 729 and 246. The tiers
  move with them. The table counts a member whose own, consensus or engine
  tier moved. By the members' own tiers, 298 moved in the whole pass at
  N = 4 and 1,483 at N = 20. Unassigned to candidate comes first (107 and
  494), then unassigned to below assignability (81 and 393), then assigned
  to candidate (67 and 322). #3599 lists its moves and bench card, and the
  owner accepted its lost recovery. So it is no finding here, and no
  GitHub issue is filed.
- **So the third measurement times more work than the second**: the passes
  hold more formulas, and the fold-in's search stage judges more samples
  again. The stages that run are the same ten.

## 3. Fold-in

One sample arrives into a batch of N that a pass left consistent: its fold
as ingest does it, then the pass that makes the batch consistent again.
Develop at `7e778f53f`. At N = 4, runs 1 to 4 are the two pairs of 2.1 and
run 5 is the curve's, under py-spy. At N = 20, run 1 is the curve's under
py-spy, and runs 2 and 3 are develop's two in 2.2's comparison. At N = 40
and 80, the curve's runs, under py-spy. The last two columns are the
earlier totals, of the second measurement's curve at `7e7a8f8dc` (its load)
and the first's at `0ffcef511` (run 1 of each N, load 10 to 47):

| N | run | load | arrival fold | pass | total | judgings | SQL | CPU over wall | peak memory | at `7e7a8f8dc` (load) | at `0ffcef511` |
| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 4 | 1 | 8 | 7.3 s | 97 s | **104 s** | 13 | 8 s | 1.05 | 670 MB | 121 s (16) | 311 s |
| 4 | 2 | 8 | 7.3 s | 88 s | **96 s** | 13 | 7 s | 1.10 | 713 MB | 121 s (16) | 311 s |
| 4 | 3 | 9 | 7.0 s | 85 s | **92 s** | 13 | 8 s | 1.10 | 660 MB | 121 s (16) | 311 s |
| 4 | 4 | 7 | 7.1 s | 88 s | **95 s** | 13 | 9 s | 1.10 | 728 MB | 121 s (16) | 311 s |
| 4 | 5 | 8 | 7.0 s | 85 s | **92 s** | 13 | 7 s | 1.10 | 776 MB | 121 s (16) | 311 s |
| 20 | 1 | 11 | 8.4 s | 364 s | **372 s** | 43 | 24 s | 1.13 | 1,065 MB | 536 s (22) | 1,360 s |
| 20 | 2 | 7 | 7.7 s | 327 s | **334 s** | 43 | 20 s | 1.16 | 1,072 MB | 536 s (22) | 1,360 s |
| 20 | 3 | 8 | 7.7 s | 324 s | **331 s** | 43 | 21 s | 1.16 | 1,066 MB | 536 s (22) | 1,360 s |
| 40 | 1 | 7 | 7.9 s | 588 s | **596 s** | 71 | 33 s | 1.16 | 1,636 MB | 935 s (14) | 2,745 s |
| 80 | 1 | 6 | 8.7 s | 1,147 s | **1,156 s** | 131 | 61 s | 1.14 | 2,767 MB | 1,486 s (5) | 5,373 s |

**Against the bar.** The 30 s line, and the 20 s goal, are still crossed
before the smallest batch measured: at N = 4 one arrival costs about three
times the acceptable time, and the cost grows with N. The arrival's fold
alone stays under 20 s at every N (7.0 to 8.7 s here, and 4.2 s median, 3.2 to 11.6 s, over the 216 arrivals of 7.3);
the pass is the cost.

**Which stages run again, and which only needed the new sample.** The fold
marks all nine stages stale, so the pass runs them all, over the whole
batch, and the batch level after them. Per stage, in the curve's runs
(seconds, and the samples it judged again):

| stage | N = 4 | N = 20 | N = 40 | N = 80 |
| -- | -- | -- | -- | -- |
| water ladders | 1 s, 0 | 2 s, 0 | 3 s, 0 | 6 s, 0 |
| known species | 1 s, 0 | 2 s, 0 | 7 s, 1 | 8 s, 1 |
| search | 52 s, 5 | 249 s, 21 | 296 s, 28 | 554 s, 48 |
| isotope lines | 8 s, 3 | 9 s, 1 | 11 s, 1 | 16 s, 1 |
| series | 19 s, 5 | 93 s, 21 | 261 s, 41 | 550 s, 81 |
| co-variation, ratio stability, checks, blends, batch level | 3 s | 7 s | 7 s | 10 s |

The series stage still judges every sample again (#3504 was closed with
MAS-1188 cancelled: every arrival moves series corroborations in every
sample, MAS-1229). The search searches only the new sample (MAS-1189,
#3505): about 1 s of searching at every N. The search stage still takes
half to two thirds of a pass, in the judgings it starts: it judges again
every sample whose members its decisions moved (5, 21, 28 and 48 at N = 4,
20, 40 and 80, against 3, 11, 25 and 43 in the second measurement).

**The isotope lines judged less.** At N = 40 and 80 that stage judged 1
sample here, where the second measurement's judged 41 and 81, 274 s and
500 s of its passes. How many it judges depends on whether the arrival
moves an isotope line's verdict, so on what the batch's decisions are. The
builds of 2.2 ran only at N = 4 and 20, where this stage judges the same
samples in all of them, so which change made it fewer at N = 40 and 80 is
not told apart. #3697 changed neither a decision nor the samples judged at
N = 4 and 20. So part of the gain from the second measurement at N = 40
and 80 is fewer judgings (108 to 71, and 206 to 131), not cheaper ones.

**What grows with N.** The judgings, as before: the series stage judges
every sample, so its cost is N times a judging. A later judging takes 1.9
to 2.2 s (median, section 5) and a first one in a fold-in's pass 8.3 to
9.9 s. So a fold-in is still about N judgings in the series, plus a search
stage that judges again the samples its decisions moved. It is linear in
N: about 14 s for every sample already in the batch, from N = 4 to 80 (11
to 17 s between neighbouring N), against about 18 s on the second
measurement's build and 67 s on the first's. Against the first, a fold-in
is 3.0 to 4.6 times cheaper at each N. Peak memory grows with N: 2.8 GB at
N = 80, against 2.7 GB and 3.0 GB before.

## 4. Whole batch

**Assign batch** from nothing on a batch of N: every sample folded without
a run, then the nine stages and the batch level. The runs are those of
section 3. The last two columns are the second measurement's curve (its
load) and the first's run 1 (load 7 to 13):

| N | run | load | fold | stages | total | per sample | judgings | of the time judging | SQL | CPU over wall | peak memory | at `7e7a8f8dc` (load) | at `0ffcef511` |
| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 4 | 1 | 7 | 14 s | 114 s | **128 s** | 32 s | 16 | 44 % | 6 s | 1.22 | 680 MB | 164 s (14) | 372 s |
| 4 | 2 | 14 | 15 s | 116 s | **131 s** | 33 s | 16 | 43 % | 7 s | 1.22 | 634 MB | 164 s (14) | 372 s |
| 4 | 3 | 6 | 14 s | 112 s | **126 s** | 32 s | 16 | 43 % | 6 s | 1.23 | 721 MB | 164 s (14) | 372 s |
| 4 | 4 | 7 | 14 s | 113 s | **127 s** | 32 s | 16 | 44 % | 6 s | 1.23 | 668 MB | 164 s (14) | 372 s |
| 4 | 5 | 6 | 14 s | 108 s | **122 s** | 30 s | 16 | 43 % | 6 s | 1.23 | 648 MB | 164 s (14) | 372 s |
| 20 | 1 | 6 | 64 s | 540 s | **604 s** | 30 s | 78 | 52 % | 20 s | 1.19 | 1,034 MB | 769 s (19) | 2,753 s |
| 20 | 2 | 41 | 85 s | 521 s | **606 s** | 30 s | 78 | 49 % | 20 s | 1.17 | 1,149 MB | 769 s (19) | 2,753 s |
| 20 | 3 | 25 | 75 s | 559 s | **634 s** | 32 s | 78 | 49 % | 21 s | 1.14 | 1,236 MB | 769 s (19) | 2,753 s |
| 40 | 1 | 11 | 135 s | 1,109 s | **1,244 s** | 31 s | 153 | 54 % | 41 s | 1.12 | 1,536 MB | 1,603 s (18) | 5,601 s |
| 80 | 1 | 4 | 227 s | 1,933 s | **2,161 s** | 27 s | 311 | 54 % | 65 s | 1.17 | 2,314 MB | 2,438 s (1) | 9,407 s |

Per stage, the curve's run at each N (seconds, samples judged):

| stage | N = 4 | N = 20 | N = 40 | N = 80 |
| -- | -- | -- | -- | -- |
| fold (every sample, without a run) | 14 | 64 | 135 | 227 |
| known species | 12, 4 | 76, 18 | 133, 33 | 255, 71 |
| search | 69, 4 | 315, 20 | 683, 40 | 1,123, 80 |
| isotope lines | 9, 4 | 50, 20 | 104, 40 | 185, 80 |
| series | 15, 4 | 92, 20 | 179, 40 | 356, 80 |
| the other five and the batch level | 3 | 7 | 9 | 13 |

**How it grows.** Linear in N, as before: 30 to 33 s a sample at N = 4 to
40 and 27 s at N = 80, at the lowest load. The second measurement read 33
to 41 s and 30 s, and the first 93 to 144 s. From nothing to a consistent
batch of 80 took 36 minutes, against 41 minutes and 2.6 hours. Against the
first measurement that is 2.8 to 4.6 times less. Against the second, whose
N = 80 run had the lower load, it is 11 % less at N = 80 and 22 % less at
N = 40. Every stage grows in step with N; none grows faster. The whole
pass judges the same samples as in the second measurement, at every N.

**A sample judged more than once.** Each sample is still judged about four
times in a pass: after known species, after the search, after the isotope
lines and after the series. Judging is 43 to 54 % of the pass. Since
MAS-1172 a later judging reuses what the pass measured of the sample.

## 5. Where the time goes, both uses

A py-spy profile of the curve's runs on develop (`profile_report.py`),
counted over every thread's busy samples. Shares of the busy time (py-spy
misses some samples under load, so its seconds run short of the timed ones;
the shares hold). The shares are inclusive and overlap: the caps and the
reference lists' ions call `resolve_lines` among others.

| | fold-in, N = 4 | whole, N = 4 | fold-in, N = 20 | whole, N = 20 | fold-in, N = 40 | whole, N = 40 | fold-in, N = 80 | whole, N = 80 |
| -- | -- | -- | -- | -- | -- | -- | -- | -- |
| the grid's rivals of the readings a batch decision weighs (`given_rivals.given_readings_rivals`) | 12.5 % | 10.6 % | 17.1 % | 14.6 % | 18.4 % | 16.2 % | 19.4 % | 15.0 % |
| `line_model.resolve_lines`, all callers | 14.8 % | 17.8 % | 18.4 % | 19.0 % | 18.5 % | 17.8 % | 19.0 % | 18.0 % |
| the tiering caps (`Judging.cap`) | 15.9 % | 15.4 % | 18.4 % | 17.5 % | 17.5 % | 17.5 % | 16.8 % | 17.7 % |
| the reference lists' ions (`target_ions_compute.generate_target_ions_from_composition`) | 16.5 % | 14.4 % | 15.1 % | 12.9 % | 14.5 % | 13.5 % | 15.5 % | 13.3 % |
| pandas row access | 1.1 % | 1.4 % | 1.1 % | 2.1 % | 1.2 % | 2.2 % | 1.1 % | 2.1 % |
| the rest of pandas | 6.0 % | 5.3 % | 5.1 % | 7.3 % | 5.2 % | 6.9 % | 5.3 % | 6.9 % |
| SQL (driver and SQLAlchemy) | 12.9 % | 8.3 % | 8.0 % | 5.5 % | 6.5 % | 5.5 % | 6.1 % | 5.6 % |
| Python threads busy on average | 0.97 | 1.00 | 0.98 | 1.00 | 0.99 | 1.00 | 0.99 | 1.01 |
| of the busy time, on the event loop's thread | 24 % | 17 % | 17 % | 15 % | 16 % | 13 % | 15 % | 14 % |

Against the second measurement's profile:

- **The grid's rivals fell from 20 to 32 % of the busy time to 11 to 19 %.**
  MAS-1346 (#3697) asks the grid of a search row only where its rivals can
  move a tier. In the fold-in at N = 20 they were 143 s of busy time and
  are 51 s. #3707 holds what is left, the lists' rows among it.
- **No one cost leads now.** The grid's rivals, `resolve_lines`, the caps
  and the reference lists' ions each take 11 to 19 % of the busy time. The
  caps' and the lists' shares rose because the total shrank.
- **SQL and pandas stay small**: SQL 5 to 8 % (13 % in the N = 4 fold-in,
  whose pass is short), pandas 6 to 9 % with its row access 1 to 2 %.

Against the first measurement, `resolve_lines` was half the busy time, the
caps 37 to 45 % and the election 9 to 14 % (2 to 3 % now); MAS-1172,
MAS-1190, MAS-1274 and MAS-1282 cut them.

**The first judging of a sample in a pass, and the later ones** (median,
from the curve's runs): a later judging, which reuses what the pass
measured of the sample (MAS-1172), takes 1.9 to 2.5 s at every N, against
2.1 to 2.8 s in the second measurement and 15 to 25 s in the first. A
first judging takes 2.9 to 4.2 s in the whole pass, where it is the
known-species stage's and judges few members. In a fold-in's pass, where
it judges every member, it takes 8.3 to 9.9 s, against 10 to 16 s in the
second measurement. The fold-in's first judgings are most of its judging
time (#3500).

### 5.1 The cores, and what a worker would be handed (MAS-1191, MAS-1161)

**CPU over wall, per step.** The process's CPU time is 1.05 to 1.23 times
its wall time in every pass (the tables of sections 3 and 4); the second
measurement read 1.26 to 1.41 before #3697. py-spy sees one Python thread
busy at a time (0.97 to 1.01 above), so what exceeds one core is native
code running beside it, numpy's among it. #3697 cut a large part of it, as
the CPU time fell more than the wall time (2.2). Per kind of step, in the
curve's runs: a judging 1.14 to 1.22, the search of a sample in a whole
pass 1.2 to 1.6, a fold of a sample 0.92 to 0.97, the batch-wide rest 0.8
to 0.9. On the 12-core box, about 11 cores stand idle for the length of a
pass. The event loop's own thread takes 13 to 24 % of the busy time
(section 5's last row): the rest is the engine's steps in `to_thread`
workers, one at a time (MAS-1161).

**The share of a pass in per-sample work.** The steps that do not depend on
the other samples of their stage: the fold of a sample (in a whole pass), a
judging, the batch search's search of a sample, and the engine's steps a stage
runs on one sample outside a judging (its election, score and caps, in the
search and the series stages: "measure on a sample" below). Against it,
the batch-wide rest: the stages' own decisions over the pooled samples,
the series walk, the readings, the writes.

| use | N | pass (CPU over wall) | fold of a sample | judging | search of a sample | measure on a sample | per-sample, all | batch-wide rest |
| -- | -- | -- | -- | -- | -- | -- | -- | -- |
| whole | 4 | 122 s (1.23) | 13 s (11 %, 0.97) | 53 s (43 %, 1.20) | 23 s (19 %, 1.62) | 23 s (19 %, 1.24) | **92.2 %** (1.27) | 9 s (7.8 %, 0.79) |
| whole | 20 | 604 s (1.19) | 63 s (10 %, 0.96) | 312 s (52 %, 1.22) | 54 s (9 %, 1.37) | 152 s (25 %, 1.22) | **96.2 %** (1.20) | 23 s (3.8 %, 0.86) |
| whole | 40 | 1,244 s (1.12) | 133 s (11 %, 0.92) | 670 s (54 %, 1.14) | 74 s (6 %, 1.26) | 333 s (27 %, 1.15) | **97.3 %** (1.12) | 33 s (2.7 %, 0.88) |
| whole | 80 | 2,161 s (1.17) | 225 s (10 %, 0.96) | 1,168 s (54 %, 1.20) | 106 s (5 %, 1.20) | 610 s (28 %, 1.21) | **97.6 %** (1.18) | 51 s (2.4 %, 0.89) |
| fold-in | 4 | 85 s (1.10) | - | 57 s (68 %, 1.17) | 1 s (1 %, 1.13) | 15 s (18 %, 1.06) | **86.1 %** (1.15) | 12 s (13.9 %, 0.84) |
| fold-in | 20 | 364 s (1.13) | - | 274 s (75 %, 1.18) | 1 s (0 %, 0.88) | 61 s (17 %, 1.04) | **92.2 %** (1.15) | 28 s (7.8 %, 0.89) |
| fold-in | 40 | 588 s (1.16) | - | 438 s (75 %, 1.21) | 1 s (0 %, 0.91) | 110 s (19 %, 1.05) | **93.4 %** (1.18) | 39 s (6.6 %, 0.91) |
| fold-in | 80 | 1,147 s (1.14) | - | 874 s (76 %, 1.17) | 1 s (0 %, 0.95) | 209 s (18 %, 1.05) | **94.5 %** (1.15) | 63 s (5.5 %, 0.93) |

Each cell: the seconds, their share of the pass and their CPU over wall time.

So 86 to 98 % of a pass is per-sample work, as in the second measurement,
and the share grows with N: the batch-wide rest stays at 9 to 63 s. A pool
of k workers could take up to (k - 1)/k of the per-sample work, if the
samples of a stage were handed out (#3507). Within a stage, the samples'
work does not depend on each other; between stages it does, so a pool would
run one stage's samples at a time.

**What would cross a process boundary for one judging.** `perf.py
crossing`, one arrival and its pass at N = 20 on develop (`7e778f53f`), at
a load of 4 at its start. Each of the pass's 43 judgings, pickled with the
highest protocol: what goes in (the context `batch_rejudge.rejudge_sample`
hands the stages: the path, the sample, the config, the run, the given
readings, the held peaks, the floors; and the sample's kept-measurement
entry), and what comes back (the result rows and the kept entry). The
second measurement's pass had 33 judgings, 21 of them first ones too:

| part | median | largest | pickle and read back, median | largest |
| -- | -- | -- | -- | -- |
| the inputs, in | 110 kB | 135 kB | 0.002 s | 0.004 s |
| the kept entry, in (empty in a first judging) | 8.0 MB | 10.6 MB | 0.036 s | 0.282 s |
| the result, out | 2.1 MB | 2.7 MB | 0.035 s | 0.045 s |
| the kept entry, out | 8.4 MB | 10.6 MB | 0.040 s | 0.283 s |
| a first judging, in and out (21) | 10.6 MB | 13.4 MB | 0.08 s | 0.28 s |
| a later judging, in and out (22) | 19.0 MB | 24.0 MB | 0.14 s | 0.38 s |

A first judging took 9.0 s (median) and a later one 1.8 s. So the crossing
is about 1 % of a first judging, but 8 % of a later one, before the pipe
itself. Its size is the second measurement's, within 3 %. Over the pass it is 6.6 s of the 236 s of judging (2.8 %,
against 5.8 s of 333 s, 1.7 %, in the second measurement). The kept entry
is most of it, and it crosses twice: a worker that kept its samples'
entries between judgings would hand back the result alone, 2 MB. The
peaks a judging reads from the database are 95 kB pickled; a worker would
read them itself. No pool was built.

### 5.2 The grid's rivals in the batch steps (MAS-1363)

A batch decision measured on a sample's members runs the stage list's
PROPAGATION path: the batch search's propagation, *Detect series*, an
import, and the batch's own judging of a sample again. Each asks the
formula grid for the rivals of the readings it judges
(`given_rivals`) and measures them in a seeded pass. `steps.py`
(`tooling/assignment_perf/README.md`, "The batch steps and their rivals")
times them one after another on the uronium batch at N = 81, folded as
ingest folds it, in a pass's order and with one store of what the pass
measured. It records each step's grid read, split by function, the two
seeded passes, the readings asked and the rivals measured.

Develop (`eb9a8d99a`, with MAS-1396's wider rival sets) against the first
cut below, side by side on copies of one database, load 23 at the start
of both:

| Step, N = 81 | develop | the cut | grid read | readings asked | readings' seeded pass | rivals' seeded pass |
| -- | -- | -- | -- | -- | -- | -- |
| Batch search | 1,220 s | 1,267 s | 185 -> 185 s | 20,678 -> 20,678 | 283 -> 313 s | 140 -> 152 s |
| Judging after the search | 1,788 s | 1,110 s | 428 -> 264 s | 47,316 -> 26,907 | 404 -> 159 s | 330 -> 205 s |
| Detect series | 273 s | 122 s | 48 -> 11 s | 3,385 -> 438 | 78 -> 34 s | 35 -> 2 s |
| Judging after the series | 375 s | 390 s | 11 -> 1 s | 422 -> 11 | 53 -> 38 s | 18 -> 20 s |
| Import (in no pass) | 563 s | 576 s | 179 -> 182 s | 26,493 -> 26,493 | 89 -> 93 s | 136 -> 135 s |
| A pass's first judging, a new store | 1,543 s | 1,365 s | 339 -> 287 s | 36,258 -> 36,258 | 387 -> 356 s | 279 -> 244 s |
| A pass's later judging | 266 s | 466 s | 0 | 0 | 28 -> 44 s | 16 -> 22 s |

The last three rows run the same code on both sides, with the same work, so
their spread is the box's load: 2 % on the import, 12 % on the first judging
and 75 % on the short later judging (266 s against 466 s). That last step ran
on develop's side after the cut's run had ended, at a load of 11 at its end
against 35.

- **Where the rivals' time goes now.** In develop's judging after the
  search, the grid read is 428 s: isotope scoring
  (`match_isotopic_pattern`) 176 s, the heuristic filter 127 s, the band
  grids (`grids_for_targets`) 78 s and the enumeration
  (`find_compositions`) 25 s. The two seeded passes, 404 s and 330 s, are
  as large as the grid read since MAS-1396 widened the rival sets: that
  judging measures 64,029 rivals. Against #3697's measurement (before
  MAS-1396 and on a batch folded another way) the numbers do not compare.
- **The cut: a stage's propagation measures through the pass's store.**
  A pass keeps what it measured of each sample's given readings
  (`KeptMeasurement`, MAS-1073), but the propagation of the search and the
  series ran with no store, so the judging after the stage measured the
  same readings and asked the grid the same again. The pass now sets its
  store around each stage (`kept_measurement.PASS_KEPT`). The judging after
  the search keeps 80,142 of its 108,376 readings and 29,183 of its 64,029
  rivals from the propagation: 1,788 s to 1,110 s. *Detect series*
  re-proposes readings on members the judging after the search measured:
  273 s to 122 s. An import runs in no pass, and keeps measuring with none.
- **No reading moved.** Every judged row of the seven steps (729,383
  rows: tier, level, density, rival set, identification level) is the same
  byte for byte, and so is what the batch stores after them: 144,160
  members, every column, the levels kept on members included, and 3,101
  anchors.
- **In a whole pass** (`perf.py whole`, the same two builds side by side):
  4,622 s to 3,834 s. The search stage 2,500 s to 1,920 s, its judging
  1,142 s to 541 s; the series 658 s to 453 s. The ledger after it is the
  same: 144,161 members and 3,101 anchors, no column differing.

What is left of #3707, by what it would take off:

- **Enumerating once per batch peak** (its point 2). Of a first judging's
  grid read, the band grids, the enumeration and the heuristic filter are
  180 s on develop, the isotope scoring 140 s. Only the first three are
  the same for every sample of the batch, and only as far as the band and
  the result cap keep each sample's own mass error exact. It needs a store
  of its own.
- **Carrying the batch search's names** (its point 4): only the search
  step has them, on the sample it searched. Not measured.
- **The lists' rows** (its point 1). Of the batch's 144,160 members,
  22,867 read a list's reading, and none has a run's row behind it: the
  batch was folded as ingest folds it, which writes no run. So the batch's
  judging keeps the level of every list row it states
  (`batch_rejudge.write_level`), and may skip none of their asks. In a
  pass, the judging after a stage reads a propagation's asks again, so
  skipping them in the propagation moves the ask rather than saving it.
  Only an import, and members with a run's row, would gain. MAS-1308,
  which would keep the level on the members a series stage re-points, has
  not merged.

## 6. Findings, ranked

Each finding with its measurement, the code, and a first guess at the fix
and its size, in its GitHub issue. Ranked by the seconds it would save at
N = 20 on develop, fold-in first: the curve's fold-in (372 s, load 11) and
whole batch (604 s, load 6). The estimates are upper bounds taken from
the measured spans and the profile's shares; several act on the same time,
so the fold-in column takes them in order, each on what the ones above
left. Merged or cancelled, and so out of the ranking: #3483 (MAS-1172),
#3505 (MAS-1189), #3506 (MAS-1190) and #3697 (MAS-1346), merged; #3504
(MAS-1188), cancelled (MAS-1229). What each took off is in 2.2.

**Fold-in**, against 30 s and then 20 s:

| rank | finding | what it removes at N = 20 | fold-in after it and the ranks above it | low-hanging |
| -- | -- | -- | -- | -- |
| 1 | Not running the batch stages on every arrival: decided (MAS-1187), section 8, being built (MAS-1224) | the pass, 364 s | the fold alone, 8.4 s here and 4.2 s median, 3.2 to 11.6 s, over the 216 arrivals of 7.3: **under the 20 s goal at every N measured** | built in MAS-1231 to MAS-1233 |
| - | the ranks below are for a pass, whenever it runs | | | |
| 2 | [#3507](https://github.com/ultra-trace-systems/mascope/issues/3507) (MAS-1191) a pass runs one sample at a time | 92 % of the pass is per-sample work that does not depend on the other samples of its stage (5.1); with 4 workers, three quarters of it, about 250 s | about 120 s | M to L |
| 3 | [#3707](https://github.com/ultra-trace-systems/mascope/issues/3707) what is left of the grid's rivals after #3697 | up to 17 % of the pass's busy time (`given_rivals.given_readings_rivals`), about 60 s on one core, a quarter of it beside rank 2 | about 105 s | its point 1 waits for the owner |
| 4 | [#3500](https://github.com/ultra-trace-systems/mascope/issues/3500) the first judging of a sample in a pass | the fold-in's first judgings, 8 to 10 s each (median), most of the judging time left | | M |
| - | already filed: [#3231](https://github.com/ultra-trace-systems/mascope/issues/3231) the fold reads every member it joins, [#3468](https://github.com/ultra-trace-systems/mascope/issues/3468) (MAS-1161) worker threads hold the loop, [#3488](https://github.com/ultra-trace-systems/mascope/issues/3488) the kept measurement's memory | | | |

Even with ranks 2 to 4 together, a full pass on every arrival stays over
30 s at N = 20, and it still grows with N: the stages are batch-wide by
nature (section 7.2). Only rank 1 brings a fold-in under the bar.

**Whole batch**, faster is better:

| rank | finding | what it removes at N = 20 |
| -- | -- | -- |
| 1 | [#3507](https://github.com/ultra-trace-systems/mascope/issues/3507) one sample at a time | 96 % of the pass is per-sample work (5.1): with k workers, up to (k-1)/k of nearly all of it |
| 2 | [#3707](https://github.com/ultra-trace-systems/mascope/issues/3707) what is left of the grid's rivals | 15 % of the busy time, about 90 s |
| 3 | [#3500](https://github.com/ultra-trace-systems/mascope/issues/3500) the first judging | part of the judging, 52 % of the pass |

The first cut of #3707 (MAS-1363, 5.2) took a stage's judging's repeat of
what its propagation measured: a whole pass at N = 81 went from 4,622 s
to 3,834 s. The rank-3 and rank-2 estimates above are from before it;
5.2 lists what is left of #3707.

**`resolve_lines` is 18 to 19 %** of the busy time at N = 20, as much as
any of the costs of section 5. Its callers are the caps' envelopes, the
reference lists' lines at the file and the grid's scoring. No issue is
open for it; one more cut would be a finding of its own.

**Not findings.** SQL is 5 to 13 % of a pass's busy time (5.5 to 8 % at
N = 20), pandas row access 1 to 2 %: reading from the database, and
pandas, are not where the time goes. Peak memory grows with N: 0.6 to
0.8 GB at N = 4, 1.0 to 1.2 GB at N = 20, 1.5 to 1.6 GB at N = 40, 2.3 GB
at N = 80 in a whole pass and 2.8 GB in a fold-in; #3488 holds the kept
measurement's share of it.

## 7. Fold-in as a design question

With a sample about once a minute, back-to-back samples mostly carry the
same assignments. It may not be right to run every batch stage on every
arrival. This section measures what that choice needs to know and lays out
the options; the choice was the owner's (MAS-1187 (Decision)). Decided on
2026-11-24: (d), the mix. Section 8 is the design.

### 7.1 How much one arrival changes

The batch's samples one at a time, in acquisition order, from a batch of 4
made consistent by a pass. "Decided" is a batch peak with a consensus
formula before the arrival.

**Where an arrival's peaks land**, with the fold alone after each arrival
(47 arrivals, the batch growing from 5 to 51 samples):

| batch size | arrivals | peaks per arrival | on a decided batch peak | on an undecided one | new batch peaks |
| -- | -- | -- | -- | -- | -- |
| 5 to 9 | 5 | 1,969 | 83.2 % | 8.0 % | 8.8 % (median 83) |
| 10 to 19 | 10 | 1,828 | 89.0 % | 10.4 % | 0.6 % (median 8) |
| 20 to 34 | 15 | 1,793 | 91.5 % | 8.2 % | 0.3 % (median 4) |
| 35 to 51 | 17 | 1,775 | 92.3 % | 7.5 % | 0.2 % (median 4) |

Past the first ten samples, an arrival brings a handful of peaks the batch
has not seen, and nine in ten of its peaks land on a batch peak whose
formula is already decided. The fold alone took 21.6 s (median; 18 to 35 s)
and did not grow with the batch.

**What the full stages change**, with a pass after every arrival: the
members the batch held before the arrival whose decision differs after its
fold and pass.

| arrival | batch size | members before | changed | consensus formula | tier | isotope line | series and records |
| -- | -- | -- | -- | -- | -- | -- | -- |
| 1 | 5 | 6,694 | 201 (3.0 %) | 3 | 89 | 2 | 156 |
| 2 | 6 | 8,363 | 251 (3.0 %) | 6 | 141 | 5 | 166 |
| 3 | 7 | 10,091 | 502 (5.0 %) | 16 | 184 | 7 | 405 |
| 4 | 8 | 12,287 | 484 (3.9 %) | 23 | 234 | 14 | 336 |
| 5 | 9 | 14,524 | 539 (3.7 %) | 32 | 347 | 34 | 307 |
| fold-in at N = 20 | 21 | 36,632 | 549 (1.5 %) | 0 | 387 | 0 | 252 |
| fold-in at N = 40 | 41 | 72,463 | 558 (0.8 %) | 108 | 279 | 108 | 441 |
| fold-in at N = 80 | 81 | 142,433 | 932 (0.7 %) | 226 | 355 | 226 | 803 |

**What a count includes.** A member's decision is its tier, role and
candidate, and its batch peak's consensus formula and ion, consensus and
engine tier, isotope line, role and records. Of the records, the series,
the batch checks, the stamped lines, the known-species claim, the water
ladder and the merged lines count by their words and flags (a verdict, a
reason, `stamped`, `claimed`, a unit), and the first three also by their
top-level counts. The numbers each sample read moves (an r, a ppm, a
share, the files holding a species) are left out, and so are the
co-variation and the flat-series flag, readings shown and never acted on.
The rows above were counted before the digest read the known-species,
water-ladder and merged-line records and the verdicts nested in the checks
and the predicted lines. The ledgers before each arrival are gone, so they
were not counted again, and they run short by those. At the 16th arrival
of section 7.3, where both ledgers are kept, the fuller count is 997
members against 744: 121 more in the series' units, 92 in the known-species
claim, 40 in the merged lines. Arrival 1, counted again with the fuller
digest on the round-2 develop (section 2.1), changes 262 members where the
table has 201: the same 3 formulas, 89 tiers and 2 isotope lines, and 220
records against 156.

Two passes over the same batch in two copies differ in about 30 members
(0.4 %, all in the series and records): that is the noise floor. The fuller
digest leaves it where it was: the repeat pairs' kept copies differ in 145
of 38,443 members at N = 20, 122 of 74,207 at N = 40 and 268 of 144,160 at
N = 80, the same counts as before, all in the records. So an
arrival moves 0.7 to 5 % of the batch's earlier decisions, mostly tiers and
series records, and few consensus formulas. That is the share of a pass's
work the arrival needed; the pass redoes all of it.


### 7.2 What each stage needs to see

Read from the code (paths under `server/backend/src/mascope_backend/api/new/peak_assignments/`).
Every stage decides on quantities pooled over the batch's samples, and every
pass runs each stage over the whole batch. None has a path that does only the
new sample's work; three have a narrow catch-up for a new sample's members,
but it runs inside the batch-wide pass.

| stage | decides on | a new sample can change, for the others | for the new sample alone, against the standing decisions |
| -- | -- | -- | -- |
| water ladders | a rung present in half a segment's spectra and 3x its decoys, per acquisition segment | the segments, and a rung's pass in them: claims added or withdrawn elsewhere | partly: the fold claims a passed rung for a sample inside a passed segment; a re-cut segment or a flipped rung needs the pass (`run_batch_water_ladders`) |
| known species | present in 2 or more files and half the partition's files, the vote | the verdict for species the new sample lacks, so claims everywhere | partly: the fold takes a present species on the batch's word; a flipped verdict needs the pass (`plan_batch`) |
| search | the unassigned anchors; the persistence split over every anchor's share of spectra; the brightest member | the split, so admission anywhere; the representative; a new anchor to search | yes for anchors already searched (`_readings_to_measure_again` proposes the standing reading); every still-unassigned anchor is searched again each pass |
| isotope lines, strip | the median intensity share over 3 or more samples, the mass scatter, the majority | the median, the window, the majority: a row stripped or held, a parent changed | partly: `strip_again` handles new members of rows already stripped |
| isotope lines, stamp | a track stamped where the ratio holds in a large enough share of samples | track verdicts, stamps elsewhere | not today; the per-sample judgement is separable, the share is not |
| series | a walk over every assigned and target anchor, decoy enrichment | families committed or not, records on or off | not today; a member that already reads the formula is skipped (`_takes_the_member`) |
| co-variation | Pearson r over shared spectra after the batch's common mode is removed | every pair's r and gate | no: batch-wide by nature (a reading, display-only) |
| ratio stability | each pair's ratio series over the samples both share | every pair's grade ("every new sample moves every pair's series", `continuity.py`) | no: batch-wide by nature (a reading) |
| batch checks | halogen lock over stamped samples, label twins, neutral pairs | all three facts | no |
| probable blends | the consensus vote, persistence hold, blend tests | every anchor the new sample has a member in | the anchors it has no member in cannot change; the fold already recomputes the ones it touches |

Two facts of the code bear on the options:

- **The fold already keeps the vote current** for the anchors the new sample
  joined (`batch_peaks_controller`'s consensus recompute at the end of a
  fold). After the fold alone, the new sample's members carry the batch's
  standing decisions and the consensus counts include it.
- **A pass judges more samples than changed.** `judge_again` judges the samples
  a stage wrote in. Most stages write only what changed, but the series stage
  writes every record again with the pass's version
  (`batch_series._write_records`, `batch_stages.stamp_versions`), so
  `batch_rejudge.series_corroborated` returns every sample whose member reads a
  standing series record: every pass judges almost every sample in the
  series stage, changed or not.

### 7.3 What skipping costs

**On develop, up to N = 40** (MAS-1199, the third measurement,
`7e778f53f`). From the same consistent batch of 4, 36 arrivals one at a
time, each folded as ingest folds it, in six copies: a pass after every
arrival; a pass after every k-th arrival and after the last, for k = 5, 10
and 20; and a single pass after the 36th, in two copies. Each ran in an env
of its own, in three lanes beside the builds and the curve: the pass per
arrival in one, k = 5 then 20 in another, and k = 10 then the two single
passes in the third. Other workers' tests took the load to 41 for a while.
Every pass ended `success`, and none was stopped.

The floor: the two single passes at N = 40 leave ledgers that differ in
10 of 72,463 members (0.01 %), all in the records (109 in the second
measurement, 0.15 %).

**How far each ledger stands from the pass-per-arrival one**, after each of
its passes, over the members both hold (the members that differ, and of
them the tiers and formulas):

| after arrival | N | k = 5 | k = 10 | k = 20 | one pass at the end |
| -- | -- | -- | -- | -- | -- |
| 5 | 9 | 809 of 16,540 (4.9 %): 201 tiers, 180 formulas | | | |
| 10 | 14 | 1,525 of 25,806 (5.9 %): 282, 262 | 1,770 (6.9 %): 319, 283 | | |
| 15 | 19 | 1,961 of 34,820 (5.6 %): 326, 316 | | | |
| 20 | 24 | 2,443 of 43,866 (5.6 %): 384, 381 | 2,901 (6.6 %): 433, 424 | 3,520 (8.0 %): 524, 489 | |
| 25 | 29 | 2,950 of 52,812 (5.6 %): 436, 409 | | | |
| 30 | 34 | 3,369 of 61,712 (5.5 %): 491, 450 | 4,294 (7.0 %): 561, 532 | | |
| 35 | 39 | 3,845 of 70,657 (5.4 %): 527, 487 | | | |
| 36 | 40 | **3,651 of 72,463 (5.0 %)**: 524, 493 | **4,840 (6.7 %)**: 599, 589 | **5,803 (8.0 %)**: 741, 676 | **6,981 (9.6 %)**: 850, 733 |

- **The distance is set by k, and passes do not close it.** At every pass
  of its own, k = 5 stands 4.9 to 5.9 % from the pass-per-arrival ledger,
  k = 10 6.6 to 7.0 %, k = 20 8.0 %, and one pass at the end 9.6 %,
  against a floor of 0.01 %. The second measurement read 4.5 to 5.3 %,
  6.2 to 6.5 %, 7.9 to 8.0 % and 9.4 %, on an engine whose decisions
  MAS-1111 has since changed (2.3). The gap does not shrink as passes add
  up: a ledger made by fewer passes is not the one made by more, and the
  difference is in the order of the decisions, not in samples left
  unjudged.
- **Most of it is in the records.** Of the members that differ, 12 to 25 %
  differ in their tier and 10 to 22 % in their batch peak's formula. Most
  of the rest differ in the series and the other records only. The
  formulas that differ are 0.7 to 1.1 % of the members compared.
- **The first measurement read 3.5 % for k = 5** at N = 9 (below); develop
  reads 4.9 % there, under the fuller digest of 7.1.

**What a pass moves of the waiting samples' decisions, and what the passes
cost.** The waiting samples are those folded since the last pass, the last
arrival aside: its members are new at that pass and have no decision
before it. The older members are those the batch held at the last pass.
Per pass, median and range:

| k | passes | the waiting members a pass moves | of them, tiers and formulas | older members a pass moves | the passes' wall time | their CPU time | against one pass at the end |
| -- | -- | -- | -- | -- | -- | -- | -- |
| 1, a pass after every arrival | 36 | none wait | | 1.9 % | 12,389 s | 14,356 s | 11.8 x |
| 5 | 8 | 68 % (67 to 76 %) | 66 %, 0.3 % | 5.6 % | 3,696 s | 4,182 s | 3.5 x |
| 10 | 4 | 69 % (67 to 80 %) | 66 %, 0.5 % | 9.5 % | 2,264 s | 2,510 s | 2.2 x |
| 20 | 2 | 74 % (69 to 80 %) | 66 %, 4.3 % | 26 % | 1,387 s | 1,577 s | 1.3 x |
| one pass at the end | 1 | 81 % | 65 %, 6.6 % | 45 % | 1,053 s | 1,145 s | 1.0 x |

- **A pass moves at least two thirds of the waiting samples' decisions,
  whatever k**, and nearly all of it in their tiers (65 to 66 % at every
  k). The fold judges a sample against the batch's standing decisions; the
  stages that would claim, strip, stamp and corroborate its members have
  not run. The waiting samples' formulas move little at k = 5 and 10 (0.3
  and 0.5 %), more when the first pass comes late: 4.3 % at k = 20 and
  6.6 % for one pass, whose waiting samples include the batch's first ten,
  where new batch peaks still appear (7.1).
- **The older members move more the longer a pass waits:** 1.9 % at a
  pass after every arrival, 5.6 % at k = 5, 45 % for one pass at N = 40.
- **Compute.** Against one pass at the end, k = 5 costs 3.5 times, k = 10
  2.2 times, k = 20 1.3 times, a pass after every arrival 11.8 times. Each
  is cheaper than in the second measurement: one pass took 1,053 s against
  1,381 s, and k = 5 3,696 s against 4,457 s. The ratios moved little. The
  per-arrival passes took 86 s at N = 5, and 483 to 558 s at N = 33 to 40.
- **The light fold** took 4.2 s median, 3.2 to 11.6 s, over the 216
  arrivals of the six sequences, flat in N.
- **Machine time.** The six sequences took 6.3 hours of steps, in three
  lanes over about 3.6 hours of wall clock; their passes took 6.9 CPU
  hours.

**On the first measurement's build** (MAS-1179, `0ffcef511`). Three
sequences from the same start, in three copies: a pass after every
arrival, after every 5th, and after the 16th alone. Each arrival's ledger
compared with the every-arrival one (members both hold):

| arrival | every 5th: pass here | differ from every arrival | of them tier | formula | after 16 alone: differ |
| -- | -- | -- | -- | -- | -- |
| 1 | no | 1,365 of 8,363 (16 %) | 1,222 | 23 | 1,352 |
| 2 | no | 2,706 of 10,091 (27 %) | 2,429 | 72 | 2,688 |
| 3 | no | 4,537 of 12,287 (37 %) | 3,730 | 322 | 4,525 |
| 4 | no | 6,301 of 14,524 (43 %) | 5,031 | 627 | 6,292 |
| 5 | **yes** | **572 of 16,540 (3.5 %)** | 144 | 140 | 7,825 (47 %) |

- **In between, the waiting samples' rows are provisional.** At each
  deferred pass, the members of the samples that waited for it, and the
  older members:

  | pass | waiting samples | their members changed | of them tier | formula | older members changed |
  | -- | -- | -- | -- | -- | -- |
  | every 5th, at arrival 5 (N = 9) | 5 | 5,648 of 7,830 (72 %) | 4,909 | 603 | 726 of 6,694 (11 %) |
  | every 5th, at arrival 10 (N = 14) | 5 | 4,596 of 7,469 (62 %) | 4,464 | 80 | 912 of 16,540 (6 %) |
  | once, at arrival 16 (N = 20) | 16 | 20,053 of 28,126 (71 %) | 17,054 | 2,008 | 998 of 6,694 (15 %) |
  | every 5th, at arrival 15 (N = 19) | 5 | 4,477 of 7,233 (62 %) | 4,433 | 14 | 671 of 25,806 (3 %) |

  The deferred pass costs what a fold-in's pass costs at that N (1,122 s at
  N = 9, 1,364 s at N = 14, 2,547 s at N = 20, under this load). Most of what differs between passes is the
  waiting samples' own tiers: the fold judges a sample against the batch's
  standing decisions, but the stages that would claim, strip, stamp and
  corroborate its members have not run.
- **They converge once the pass runs**, to 3.5 % of the every-arrival ledger
  at the 5th arrival, against a noise floor of 0.4 %. At the 16th arrival,
  where the every-5th and the once-at-the-end sequences have both just run a
  pass, their ledgers differ in 997 of 36,632 members (2.7 %; 965 of them in
  the records, 93 tiers, 70 formulas), read from the two kept copies with
  the fuller digest of 7.1. The table's rows were counted with the earlier
  digest and run short by the known-species claims and the merged lines. The rest is the
  order of the passes: a ledger made by fewer passes is not exactly the one
  made by more.
- **What skipping saves.** Over the 16 arrivals from N = 5 to 20, a pass
  every 5th arrival cost 4,812 s of passes (four), once at the end 2,547 s,
  against about 14,000 s for a pass on every arrival (its passes measured
  315 s at N = 5 rising to 1,333 s at N = 20).


### 7.4 The options

Four ways to fold samples in during acquisition. The costs are the
measured ones of sections 3 and 7.1 to 7.3, at the load of section 2.

| | (a) everything on every arrival, made fast | (b) a light fold on arrival, the batch stages deferred | (c) the batch stages triggered by need | (d) a mix: (b) on arrival, (c) or a count as the trigger, a full pass at the end |
| -- | -- | -- | -- | -- |
| on arrival | the fold and a pass of all nine stages | the fold alone: the sample's own judging against the batch's standing decisions, and the consensus of the batch peaks it joined | the fold, then the pass when the arrival crosses a line | the fold; the pass on a count or a need |
| cost per arrival today | 311 to 334 s at N = 4, 1,360 s at N = 20, 5,373 s at N = 80, growing linearly with N | the fold: 21.6 s median, 18 to 35 s, flat in N up to 51 | the fold, plus a pass on the arrivals that cross the line | the fold, plus a pass every k arrivals: at k = 5 and N = 20, 27 s on four arrivals and 27 s plus a 1,333 s pass on the fifth |
| what it takes to meet 30 s | every finding of section 6 together, and the pass's cost no longer growing with N; not in reach with all of them at N = 20 | met today at every N measured | met on the arrivals that do not cross the line | met on the arrivals between passes |
| what the user sees | the ledger current after every arrival | the new sample's rows with the batch's standing decisions; the batch-wide readings (series, co-variation, ratio stability, checks, blends) as of the last pass | as (b), with a pass when it matters | as (b) |
| what it needs to decide | nothing new | when to run the pass: a timer, a count of arrivals, the end of acquisition (a sequence's last file, or the instrument idle) | a measure of need: new peaks, peaks on undecided batch peaks, tiers the fold moved, past a share | both |

**The state in between, for (b) to (d).** After a light fold a sample's
members carry the batch's standing decisions: each joined batch peak's
consensus is recomputed with the new member (section 7.2), and the sample's
tiers are what its own judging gives against them. What the sample does not
have yet is what only the batch stages decide: the claims a changed
known-species or water-ladder verdict would make, a search of its new peaks,
its isotope strips and stamps, its series records, and the batch-wide
readings. The stages are already marked stale by the fold
(`batch_stage` rows, served as the stages' standing), so the ledger has the
state to show; what it would need is to say it per sample: "folded, the
batch stages not yet run since", with the count of samples waiting, beside
the **Assign batch** control that runs the pass. A sample's rows in that
state are no different in kind from a batch whose stages are stale today.

**What the measurements say for the choice.**

- One arrival moves 0.7 to 5 % of the batch's earlier decisions (7.1), but
  a full pass redoes the whole batch to find them, and it costs ten to 180
  times the bar (section 3). The findings of section 6 together do not
  bring it under 30 s at N = 20.
- The light fold meets the bar at every N measured, and nine in ten of an
  arrival's peaks land on a decided batch peak. But the waiting samples'
  rows are provisional: the next pass moves 72 % of their members' decisions,
  most of them tiers (7.3). A ledger that shows them as final would be
  wrong for a while.
- Deferred passes converge: after the pass the ledger is within 3.5 % of the
  every-arrival one.

The choice was the owner's: MAS-1187 (Decision), decided on 2026-11-24 for
(d). Section 8 is the design.

## 8. The design: a light fold on arrival, the batch stages deferred

The owner chose (d) on 2026-11-24 (MAS-1187): a light fold on arrival, so
acquisition never falls behind, with the bar at 20 s the goal and 30 s
acceptable at any batch size. A pass of the batch stages starts on its own on
a count of arrivals or a timer, and always at the end of acquisition. The
samples folded since the last pass are shown as provisional until it runs. A
trigger by need, (c), is not built now; it can come later as one more
trigger. This section is that design, read from the code as it is on
develop and from the data of section 7. It builds nothing; its steps are
8.8.

Paths below are under `server/backend/src/mascope_backend/api/new/peak_assignments/`
unless they say otherwise.

### 8.1 The light fold

**The light fold is today's ingest fold, unchanged.** It is the arrival's
part of section 3's fold-in, without the pass a person had to press. What
runs on arrival, in order:

1. Matching, as for every sample (`match_compute_sample`, in
   `api/controllers/sample/files/process/service.py`).
2. The fold (`service.auto_assign_sample_peaks` ->
   `batch_fold.fold_sample_peaks_without_run`): the INGEST_FOLD path of
   `pipeline.py`. The pre-passes, Stage A on the known set, the judging
   rounds, the tiering rules and the identification level run as for a run
   of the sample with the untargeted search off.
3. The sample's rows become members of its batch's batch peaks
   (`batch_fold.keep_fold` -> `fold_sample_into_batch_peaks`). The consensus
   of every batch peak it joined is recomputed with it
   (`batch_peaks_controller`).
4. The model the fold scored at is kept for the sample
   (`model_readers.record_sample_model`).
5. Every batch stage is marked stale, reason `fold`
   (`batch_peaks_controller.py`, `batch_staleness.mark_every_stage_stale`),
   in the fold's own transaction under the batch's fold lock. A stage that
   is running keeps running, and ends stale (`batch_stages.finish_stage`).

It costs 21.6 s median, 18 to 35 s over 47 arrivals, flat in N (7.1).

**What does not run on arrival.** None of the nine stages. No untargeted
search of the sample's own peaks: ingest runs with `run_untargeted=False`,
and its new batch peaks wait for the batch search. No per-sample run row
under the default `peak_assignment_ingest_ledger = "batch"`. Nothing that
runs on arrival today stops running: the change is what runs after it.

**What marks the stages stale** stays the fold's mark. The batch's
assignment status already reads a fold's mark as no reason of its own where
`new_samples` explains it (`batch_assignment_status.stale_reason`), so the
status says *N samples added since the last assignment*, not *stages stale*.

### 8.2 A provisional sample

A sample is **provisional** from its fold until a pass covers it: it is
folded, in the batch, and not in the newest completed pass's `samples`
(`batch_stages.last_pass`, which records the samples a pass read as it
started). These are the **waiting** samples. The per-sample state and the
batch's count are read from this one set, so they can never disagree. A
failed or cancelled pass covers nothing.

**Folded** means the sample has a kept model (`sample_measurement_model`,
written by every run-less fold: `batch_fold.keep_fold` on ingest and the
ledger's rebuild) or a completed run of its own (`peak_assignment_run`,
status `completed`, which the `sample` ingest ledger and an explicit run
write, and which folds its rows into the batch peaks on completion). One
query against the batch's samples reads it.

**A sample that was never folded** is not waiting and not provisional. The
status read's `new_samples` holds it too, but the waiting set leaves it
out. Four ways lead there:

- the ingest peak ceiling skipped it (`peak_assignment_ingest_max_peaks`,
  in `service.auto_assign_sample_peaks`);
- its fold raised, which that function logs and swallows;
- it was ingested with `peak_assignment_on_ingest` off;
- the engine refuses it: `sample_inputs.ineligible_reason` gives a reason,
  and `batch_fold._fold_sample_peaks_without_run` logs it and writes
  nothing. The reason is a blank (`instrument_function_id` is None, as the
  converter records blanks on ingest) or an m/z calibration that is not
  verified (ingest records one when a calibration is withheld or fails).
  Both land in acquisition batches as a matter of course.

The first three can be folded by a person; the fourth cannot. A run of its
own is refused on the same check (the per-sample route answers 422 with
`SAMPLE_INELIGIBLE_CODE`), and **Assign batch** with `fold="always"` skips
it again in `backfill_sample_batch_peaks`. So the design names the two
kinds apart: **not folded** (the first three) and **refused** (the
fourth).

A pass does not fold it either: `fold="auto"` folds only on
`batch_stages.fold_reasons`, which looks at the batch, never at a sample
without members. The pass still records it in `samples`. So "covered by a
pass" alone would call it decided while it has no rows. The design keeps
the two apart:

- it does not count toward k, and does not start the timer (8.3);
- a pass started on its own does not fold it, as a person's **Assign
  batch** does not today: the ceiling skipped it on purpose, a fold that
  raised would likely raise again in the pass, and with ingest off the
  trigger is off (8.3);
- it carries words of its own, before and after a pass (8.6). A sample not
  folded reads *Not folded on arrival*, with the two ways to fold it a
  person has today: a run of its own, or **Assign batch** with every sample
  folded (`fold="always"`). A refused sample reads its reason and no remedy
  that would not work: *Blank sample: no peaks to assign*, or *m/z
  calibration not verified: recalibrate the sample, or accept its fit, to
  assign it*. Once its
  calibration is verified (a recalibration, or an operator's acceptance
  of a fit under `quality_gate: "enforce"`) it is an ordinary not-folded sample, and the two
  ways reach it;
- the batch's *N not folded* counts the not-folded samples only, the ones
  a person can act on. Refused samples are left out of every count: a blank
  is expected in an acquisition batch, and its own sample says why it has
  no rows.

What its rows carry, against what the batch will say after the pass:

| reading | on a provisional sample | the batch's word? |
| -- | -- | -- |
| the formula of a batch peak it joined | the consensus, recomputed with its member (8.1, step 3) | yes, as of now |
| known species and water ladders | the fold takes a species present and a passed rung on the batch's standing verdict (7.2) | yes for the standing verdicts; a verdict the sample would flip waits for the pass |
| its tier | its own judging against the batch's standing decisions | **no**: the claims, strips, stamps and corroborations a pass judges it under have not run. The pass after five light folds moved 62 to 72 % of the waiting members' decisions, most of them tiers (7.3) |
| series corroboration | none judged for its members | **no** |
| isotope lines | not stripped or stamped for it (`strip_again`, the stamp) | **no** |
| its new batch peaks (about 4 an arrival past ten samples, 7.1) | unassigned, not searched | **no** |
| co-variation, ratio stability, batch checks, probable blends | as of the last pass, without it | **no**: readings of the batch |

The older samples are not provisional, but a pass moves some of their
decisions too: 3 to 15 % after a deferred pass (7.3). The batch's status
covers that (*behind*); marking every member of a batch provisional would
say nothing.

### 8.3 The triggers

A pass starts on its own when the first of three things holds.

- **The count.** k samples are waiting (8.2: folded and not covered).
- **The timer.** The oldest waiting sample has waited T minutes, read off
  `SampleItem.sample_item_utc_created`. It bounds how long a sample stays
  provisional when samples come slowly.
- **The end of acquisition**, the first of: the newest waiting sample's file
  carries an acquisition record whose sequence does not loop and whose step
  is the last one (`SampleFile.acquisition`; `Sequence.loop` and
  `step_index` in `libraries/sdk/src/mascope_sdk/acquisition.py`); a newer
  file of the same instrument went to another batch; or no sample has
  arrived for Q minutes, the quiet period. An acquisition batch is one day
  of one mode (`acquisition_batch_name` in `process/service.py`), so the
  second catches the day's turn at the instrument's midnight and a change of
  mode. The quiet period catches the rest: a looping sequence stopped, an
  instrument switched off. Most acquisition loops, so the first is rare.

**Where the count lives: nowhere new.** It is the size of the waiting set
(8.2), read from what the last pass recorded and the batch's samples
(`batch_stages.batch_samples`), one query each. No counter is stored, so it
survives a restart, two workers read the same number, and any pass that
completes resets it, whoever started it. A batch with no completed pass yet
has every sample waiting: its first pass starts on its k-th sample, and the
status reads `folded_only` until then.

**Which batches.** Only ACQUISITION batches: ingest folds into those alone.
Only with peak assignment on, and on at ingest
(`config.peak_assignment_enabled`, `peak_assignment_on_ingest`). **Both
ingest ledgers** (`peak_assignment_ingest_ledger`): on `batch`, the fold
writes members and no run; on `sample`, `assign_sample_peaks` writes a run
and folds it into the batch peaks on completion (the comment in
`auto_assign_sample_peaks`). Either way the batch's stages go stale the same
way, through `fold_sample_into_batch_peaks`, and the sample is folded in
8.2's sense. A trigger on one ledger only would leave the other's batches
stale until a person presses **Assign batch**, for no reason the ledger
gives.

**Where it is checked.** After each fold commits, in the worker that folded
the sample. And by a sweep in every worker's lifespan (`app/fast.py`), once a
minute, over the batches with a waiting sample: the timer and the quiet
period fire when nothing arrives, so an arrival cannot be what checks them.
There is no scheduler in the backend today; the sweep is the smallest one.

**The pass it starts** is the pass a person starts: `batch_stages.assign_batch`
with `fold="auto"`, on the batch's own settings, action `assign`, so the
status, Details and Run history read it as a pass with no change. Its run
records why it started (`trigger`: `count`, `timer` or `end`, and the count
it saw) and no user. It runs as a task of the worker, in a set of its own
in the trigger's module, observed as the ingest pipelines' tasks are
(`_observe_background_task` in `process/service.py`), but **not in
`_background_tasks`**. That set is the one `drain_auto_process_tasks` waits
on at shutdown, for up to `AUTO_PROCESS_DRAIN_TIMEOUT_S` (60 s), before it
cancels what is left. A pass kept there would hold every deploy for that
minute and then be cancelled anyway. The lifespan (`app/fast.py`) cancels
the auto passes' set at once instead, before the drain (8.7).

**An arrival during a pass** folds as it does today, under the fold lock;
the pass reads unlocked and writes under the lock. The pass recorded its
samples as it started, so the arrival stays waiting, and the stages it
marked stale end stale. When the pass ends, the rule is checked again at
once. While samples come faster than a pass, the passes run back to back,
and the number waiting is the pass's length over the arrival interval, not
k.

**A person's Assign batch always works**, as it does today, and covers every
waiting sample, so the count resets when it completes. The trigger never
refuses it or waits for it. While a pass runs, whoever started it, a person's
press is refused with 409, as it is today (`batch_runs.start_run`); the
running pass covers what waited when it started, and the next starts on its
own when it ends if the rule holds.

```mermaid
flowchart TD
  A[Sample arrives] --> B[Light fold]
  B --> C{Pass running?}
  C -- yes --> W[Sample waits]
  C -- no --> D{"k waiting, T passed, or acquisition ended?"}
  D -- no --> W
  D -- yes --> E{Held after a failure or a cancel?}
  E -- yes --> W
  E -- no --> P[Pass of the batch stages]
  P --> F[Pass ends: check again]
  F --> D
  S[Sweep, once a minute] --> D
```

### 8.4 The defaults, and what the data says

The data does not pick the defaults, and this note picks none. MAS-1230
(Decision) was decided on 2026-11-27 as a hold: it waits for the pass's
curve on develop (section 3), the arrivals run of 7.3 and a site's arrival
gaps (MAS-1344), and takes no number before them. The first two are here,
measured on develop at `7e778f53f`:

- **What a pass costs against N.** The fold-in's pass took 85 to 97 s at
  N = 4, 324 to 364 s at N = 20, 588 s at N = 40 and 1,147 s at N = 80
  (section 3): about 14 s for every sample already in the batch. That is a
  fifth of the first measurement's 67 s, and less than the second's 18 s.
  In the arrivals run, a pass after every arrival took 86 s at N = 5 and 483 to 558 s at N = 33 to 40 (7.3).
- **How many samples arrive during one pass, at a sample a minute:** as
  many as the pass takes minutes. 1 to 2 at N = 4, 5 to 6 at N = 20, about
  10 at N = 40 and about 19 at N = 80. The second measurement read about
  2, 6 to 9, 15 and 25. It replaces this section's estimate of 8 to 22 at
  N = 20, made before MAS-1172 and the changes after it.
- **The count moves where the ledger ends up, a little.** After each of
  its passes, a pass every 5th arrival leaves a ledger 4.9 to 5.9 % from
  the one a pass after every arrival makes, every 10th 6.6 to 7.0 %, every
  20th 8.0 %, and one pass at the end 9.6 %, at N = 40. Two identical
  passes differ in 0.01 % (7.3). More passes do not close the gap: a
  ledger made by fewer passes is not the one made by more.
- **The count sets how many samples are provisional, and the cost.** A
  pass moves at least two thirds of the waiting samples' member decisions,
  nearly all of them tiers, whatever the count (67 to 81 %, 7.3). Over the
  36 arrivals from N = 5 to 40, passes every 5th arrival cost 3.5 times
  one pass at the end, every 10th 2.2 times, every 20th 1.3 times, and a
  pass after every arrival 11.8 times.
- **Nothing was measured for the timer or the quiet period:** they wait
  for a site's arrival gaps (MAS-1344, a prod job).

Before these numbers, this section proposed k = 5, T = 30 minutes and
Q = 15 minutes; MAS-1230 holds those open.

### 8.5 Where the settings live

- **The instance's, in the runtime `[meta]` config**, beside
  `peak_assignment_on_ingest` (`libraries/runtime/src/mascope_runtime/config.py`,
  read in `config.py`): on or off, k, T and Q, with MAS-1230's defaults, in
  `docs/maintaining.md`. They are the defaults because acquisition batches
  are made by ingest one a day per mode, and a setting kept only on the
  batch would have to be set again every day.
- **A batch's own, where it differs** (MAS-1233): a column of its own on the
  batch, `SampleBatch.auto_pass`, edited in **Edit assignment settings**
  (`server/frontend/src/lib/dialogs/DialogBatchAssignSettings.vue`, MAS-1017)
  and saved through the batch's PATCH. Not inside
  `SampleBatch.assignment_settings`: those are hashed (`config.settings_hash`),
  and a pass on another hash runs every stage from the first and reads
  *settings changed* (`batch_stages.plan_pass`,
  `batch_assignment_status.settings_reason`). When a pass runs does not change
  what it computes, so saving it must not do that.

### 8.6 What the user sees

- **On the sample** (**This sample**, `AssignmentRunBar.vue` in
  `server/frontend/src/lib/panes/PaneBrowserMatch/`): *Folded on arrival · the
  batch stages have not run since*, and when the next pass is due (*after 2
  more samples*, *by 14:30*, *when acquisition ends*). In its ledger
  (`PaneBrowserAssignment.vue`), the tier marks of its rows carry a
  provisional mark, with a tooltip that says the tier may move at the next
  pass. Served on the fold's synthetic run of the sample (`fold_view.py`) as
  `provisional` and `folded_utc`, and on a run of its own that no pass has
  covered.
- **On a sample that was never folded** (8.2): *Not folded on arrival*, in
  place of the provisional line, with the two ways to fold it: a run of its
  own, or **Assign batch** with every sample folded. It says the same after
  a pass, which does not fold it. Served as `folded: false` beside
  `provisional`.
- **On a refused sample** (8.2: a blank, or an m/z calibration not
  verified): its reason in place of the provisional line, *Blank sample: no
  peaks to assign* or *m/z calibration not verified: recalibrate the
  sample, or accept its fit, to assign it*, and neither way to fold it. Served as `folded: false` with
  `refused` set to the reason `ineligible_reason` gives, read on the status
  read, not stored.
- **On the batch** (the batch assignment status of MAS-1015,
  `BatchAssignControl.vue` and `stores/batchAssign.js`): *5 samples waiting
  for the batch stages · next pass after 5*, or *by 14:30*, and *2 not
  folded* where the batch has samples a person can fold (refused samples
  are not counted), beside **Update
  assignment**, which runs the pass now. While a pass started on its own
  runs: *Assigning on its own · 5 samples arrived*, in place of *Another user
  is assigning this batch*. When the trigger holds after a failed pass: *Held
  after a failed pass*, with **Retry**. The status read serves these in a new
  `auto_pass` block (MAS-1231).
- **In Details and Run history** (MAS-1016, `BatchAssignDetails.vue`,
  `BatchRunHistory.vue`, `batchPass.js`): a pass started on its own says
  why, *started on its own: 5 samples arrived*, or *... at the end of
  acquisition*.
- The user page is `docs/user/how-it-works/peak-assignment.md`, "Assigning
  a batch", "Where the batch stands" and "Reading the ledger".

### 8.7 What can go wrong

- **A pass fails.** It stops at a stage, keeps the stages before it and
  leaves the rest stale (MAS-983, `batch_stages.assign_batch`); the batch
  reads `failed`. The trigger holds: it starts no pass on the same samples,
  which would fail again, and starts one only when the rule holds for
  samples that arrived after the failed pass started. A person's **Retry**
  works as it does today.
- **A pass is cancelled.** By a person: the same hold, so a cancel is not
  undone a minute later. By a shutdown: a pass started on its own is
  cancelled at once, not drained: a pass can take an hour, and a deploy must
  not wait for it. `drain_auto_process_tasks` waits up to 60 s for every task
  in `_background_tasks`, rematch tasks included, so the pass is kept in a
  set of its own that the lifespan cancels before the drain (8.3), then
  waits for a bounded grace, as the drain does for what it cancels
  (`_DRAIN_CANCEL_GRACE_S`, 10 s), so its task closes its run as cancelled.
- **A sample's fold fails, or never runs.** Ingest logs it and goes on
  (`auto_assign_sample_peaks`); the ceiling and ingest off skip it on
  purpose. The sample is not folded (8.2): it does not count, it does not
  hold the trigger, the pass does not fold it, and it reads *Not folded on
  arrival* until a person folds it.
- **The engine refuses a sample** (a blank, or an m/z calibration not
  verified; `sample_inputs.ineligible_reason`). Neither the fold, nor a run
  of its own, nor `fold="always"` writes its rows. It is never folded and
  never counted (8.2); it reads its reason with no remedy, or, for the
  calibration, that a recalibration or an accepted fit lets the sample be
  assigned.
- **A restart between a fold and its pass.** Nothing is lost: the count, the
  timer's start and the quiet period are read from the database (8.3), and
  the first sweep after the start finds the batch due. A pass interrupted by
  the restart is closed by its own task as cancelled, with
  `batch_stages.INTERRUPTED_ERROR`, on a clean shutdown; on a kill, startup
  closes it as failed, with `STUCK_BATCH_RUN_ERROR`
  (`reset_running_batch_peak_runs` in
  `db/admin/peak_assignments/reset_running_runs.py`). Either way the trigger
  reads it as interrupted, not held, and the sweep starts it again once.
- **Two workers.** Each checks after its own folds and sweeps every batch.
  Two that find one batch due race on `batch_runs.start_run`, which takes
  the fold lock and refuses the second (`BatchRunInFlightException`); the
  loser stands down. Two folds in two workers already serialise on the fold
  lock.
- **A batch that never ends, or grows faster than its pass.** An acquisition
  batch ends at the instrument's midnight. Inside the day, a pass's cost
  grows with N: about 14 s for every sample already in the batch on
  develop (section 3; 67 s on the first measurement's build). With a sample
  once a minute and k = 5, the passes run back to back from about N = 18,
  where a pass takes five minutes, and the waiting set grows with the pass:
  about 19 samples at N = 80. One core is then busy all day, and a
  pass at N = 80 holds about 2.8 GB in the worker that runs it. The
  findings that shorten a pass are #3507 (one sample at a time) and what is
  left of the grid's rivals (#3707). Whether a pass should stop starting on its
  own past a size is open (8.9).
- **A person curating while passes start on their own.** A pin made during a
  pass is kept and marks the stages stale (`batch_curation.py`), but the
  pass moves tiers under the person reading them, and the batch-level routes
  (a rebuild, a stage on its own) are refused while it runs
  (`batch_stages.check_no_run_in_flight`). The batch's own switch (MAS-1233)
  turns the trigger off for that batch.
- **Run history fills with passes started on their own.** A batch keeps its
  newest five runs (`BATCH_RUN_KEEP`, `batch_runs.py`), so at k = 5 a
  person's pass leaves the history after 25 arrivals. Open (8.9).
- **The snapshot.** Every pass snapshots the current run as it starts
  (`batch_runs.start_run`). Its cost at N = 80 was not measured apart from
  the pass's.

### 8.8 The steps

| issue | step | blocked by | user page |
| -- | -- | -- | -- |
| MAS-1230 | Decision: the defaults k, T and Q, and on by default | nothing | |
| MAS-1231 | the trigger and the pass started on its own, the instance's settings, the status read's `auto_pass` block | MAS-1224, MAS-1230 | `docs/user/how-it-works/peak-assignment.md`, `docs/maintaining.md` |
| MAS-1232 | the provisional state served per sample, and shown on the sample, in its tiers and beside **Assign batch** | MAS-1224, MAS-1231 | `docs/user/how-it-works/peak-assignment.md` |
| MAS-1233 | a batch's own setting in **Edit assignment settings**, kept out of the settings hash | MAS-1224, MAS-1231 | `docs/user/how-it-works/peak-assignment.md`, `docs/maintaining.md` |

MAS-1232 and MAS-1233 touch different files and can be built side by side
once MAS-1231 is in.

### 8.9 What stays open for the owner

1. **The defaults** of 8.4: MAS-1230 (Decision).
2. **A ceiling on the size** past which a pass no longer starts on its own,
   while #3507 and #3707 are open (8.7). Proposed: none now; the batch's own
   switch turns it off where a pass is too long, and section 3 says how
   long.
3. **Run history.** Whether passes started on their own count against the
   five runs a batch keeps, or are kept apart so a person's pass stays in the
   history. Proposed: they count, as any pass does; revisit if users miss
   their own passes.
4. **Who may stop it.** As designed, any editor may cancel a pass started on
   its own, and the cancel holds the trigger until new samples arrive.
5. **The trigger by need**, (c) of 7.4, once a measure of need is tested on
   the arrivals data. It would be one more reason in MAS-1231's rule.

## 9. Not measured

- **An idle box.** Every run shared the box with other workers (section 2):
  the first measurement's at a load of 7 to 47, the second's at 1 to 25,
  the third's at 4 to 41.
  The seconds are upper bounds; develop's whole pass at N = 4 took 126 s at
  load 1 and 185 s at load 17.
- **Another batch or instrument.** One batch, the demo's uronium Orbitrap
  batch. The bromide batch, TOF data and batches of hundreds of samples were
  not run. #3231 has the fold on batches grown to 5,000 samples.
- **What MAS-1186 saves.** No two samples of the demo share a
  resolving-power function, so a first judging had nothing to share (2.2).
  A batch whose samples share one would show it.
- **Each change at N = 20.** The chain of 2.2 at N = 20 covers MAS-1189,
  MAS-1190, MAS-1274 and MAS-1045; MAS-1172, MAS-1186 and MAS-1282 were
  timed at N = 4 alone.
- **Each change since the second measurement at N = 20.** MAS-1111 and
  MAS-1346 were timed at N = 4 and 20, MAS-1250 at N = 4 alone (2.2). At
  N = 40 and 80 only develop ran, so why the fold-in's isotope-lines stage
  judges 1 sample there and not 41 and 81 is not told apart (section 3).
- **A sample's own engine run.** Ingest folds without a run, and so does the
  whole pass from nothing. The explicit run on one sample, with its
  untargeted search, was not timed here; the bench's control card times it.
- **The kept measurement's memory** alone (#3488): peak memory is measured
  for the whole process only.
- **A worker pool.** 5.1 measures what a pool could take and what it would
  hand a worker; no pool was built.

## 10. Storage: what a pass rewrites

### 10.1 The batch peaks' records (MAS-1929)

[#4271](https://github.com/ultra-trace-systems/mascope/issues/4271) found
that a pass updates each batch peak's row 8 to 10 times, mostly to write the
`provenance` records again, and asked whether an unchanged record could be
left alone (MAS-1919). This is what the updates are and how much of what they
write is new.

**How it was measured.** `storage.py` (`tooling/assignment_perf/README.md`,
"What is on disk") on the uronium batch, on develop at `b15046896`. Three
steps one after another on one copy: a whole pass from nothing; *again*,
every stage from the first on a batch where nothing changed; and a fold-in,
one more sample and its pass. The records were dumped after each. The
counts are of rows, statements and records, so they do not depend on the
box, and the updates counted are the database's own count to the row in all
six steps. **Assign batch** where nothing changed runs no stage and writes
nothing: *again* is made by asking for the first stage.

**Who updates the rows.** Rows updated, N = 20 (2,855 batch peaks; 2,859
after the fold-in), by the stage and what it was writing:

| stage | what | whole | again | fold-in |
| -- | -- | -- | -- | -- |
| fold, or the arrival's | the consensus | 2,882 | - | 1,811 |
| known species | its record | 15 | 15 | 15 |
| | its version | 15 | 15 | 15 |
| search | the names it found and its marks | 1,899 | 0 | 11 |
| | the consensus | 1,793 | 17 | 1,170 |
| isotope lines | the strips | 84 | 0 | 30 |
| | the stamped lines' records | 2,117 | 2,118 | 2,122 |
| | their version | 2,142 | 2,118 | 2,131 |
| series | its record | 436 | 436 | 439 |
| | its version | 436 | 435 | 438 |
| | the consensus, and names | 42 | 0 | 15 |
| co-variation | its three records | 2,085 | 2,085 | 2,088 |
| | their version | 2,085 | 2,085 | 2,088 |
| ratio stability | `continuity` | 1,963 | 2 | 1,433 |
| batch checks | its record | 2,113 | 2,113 | 2,116 |
| | its version | 2,113 | 2,113 | 2,116 |
| level | the calibrated window | 2,085 | 2,085 | 2,088 |
| | its version | 2,085 | 2,085 | 2,088 |
| judging again, every stage | | 127 | 0 | 1 |
| **all** | | **26,517** | **17,722** | **22,215** |
| per batch peak | | 9.3 | 6.2 | 7.8 |
| writing `provenance` | | 22,581 | 17,720 | 19,554 |

At N = 4 it is the same picture: 9.7, 6.4 and 8.6 updates per batch peak.

- **Every record is written twice.** A stage writes its records, and then
  `batch_stages.stamp_versions` reads every row back and writes the same
  records again with the stage's version in them. That second write is 33 %
  of a whole pass's updates, 40 % of a fold-in's and 50 % of *again*'s. The
  version is known before the stage runs (`batch_marks.STAGE_VERSION`), so
  the first write could carry it.
- The rest is about one update per recording stage, for the three quarters
  of the batch peaks it records something on, and the consensus.

**What moved in the records.** How many of each stage's records differ
between two dumps, N = 20: as stored, and with the run ids and the version
set aside. Setting the run ids aside alone changes nothing: the version, a
count of the stage's runs, differs wherever the run does. *In both* is of
the first two dumps; the fold-in's pair differs by a few.

| stage | record | in both | again: as stored | again: moved | fold-in: as stored | fold-in: moved |
| -- | -- | -- | -- | -- | -- | -- |
| known species | `known_species` | 15 | 15 | 15 | 15 | 15 |
| isotope lines | `diagnostic_isotopologues` | 2,063 | 2,063 | 0 | 2,064 | 1,184 |
| | `stamped_isotopologue_of` | 56 | 56 | 0 | 56 | 45 |
| | `merged_isotopologue_of`, `merged_isotopologues` | 56 | 0 | 0 | 20 | 20 |
| series | `series` | 435 | 435 | 0 | 434 | 4 |
| co-variation | `co_variation` | 1,371 | 1,371 | 0 | 1,371 | 1,270 |
| | `flat_series` | 2,085 | 2,085 | 0 | 2,085 | 2,085 |
| | `route_fact` | 1,371 | 1,371 | 631 | 1,371 | 934 |
| ratio stability | `continuity` | 1,963 | 2 | 2 | 1,431 | 1,431 |
| batch checks | `batch_checks` | 2,113 | 2,113 | 4 | 2,113 | 1,426 |
| level | `calibrated_window` | 2,085 | 2,085 | 0 | 2,085 | 1,939 |
| no stage | the consensus's five values and `searched_empty` | 13,855 | 34 | 34 | 3,565 | 3,565 |
| **all** | | **27,468** | **11,630** | **686** | **16,610** | **13,918** |

- **Where nothing changed, 94 % of the rewritten records are the same but
  for their stamps.** What is left is `route_fact`'s `r` (631, by 0.003 at
  the median and 0.04 at most) and 55 others. That `r` is read beyond the
  batch's common trend, and 17 batch peaks' votes did move between the two
  passes; whether those moved the trend was not traced. At N = 4 it is 24
  of 7,927.
- **Where a sample arrived, most of them did change**: 84 %. Nearly all of
  it is counts and measured numbers that move with every sample
  (`n_spectra`, `n_present`, a spread, a `z`, a line's m/z), not verdicts.
  The series is the exception: 4 of 434.
- **The ratio stability already does this.** It compares its record with
  the stored one without its time stamp (`continuity._settled`) and writes
  only what differs: 2 rows of 1,963 in *again*. The other stages compare
  nothing. SQLAlchemy leaves out an update whose value is equal, so
  their stamps alone are what makes every row a write.

**What each cure would save**, by these counts, in rows updated at N = 20.
The second and third count, per stage, the batch peaks with a record that
moved between the dumps, so they are estimates:

| | whole | again | fold-in |
| -- | -- | -- | -- |
| now | 26,517 | 17,722 | 22,215 |
| the version in the first write | 17,641 | 8,871 | 13,339 |
| and a record left alone where only its stamps moved | 17,641 | about 700 | about 11,200 |
| of these, a changed record written for its numbers | - | about 650 | about 6,700 |

So leaving an unchanged record alone pays where a pass is run again. For a
fold-in, which is the case #4271 is about, the double write is the larger
part, and what remains needs a cheaper write (a row or a column per record,
or one write at the end of the pass), not fewer of them.

**What leaving a record alone would touch.** Its version and run id would
then be those of the pass that last changed it, and some readers compare
them with the current ones: `batch_rejudge.series_corroborated` takes only
the series records of the stage's version, and `batch_vetoes` holds a check
to the run that stamped its line. Those need the stage's row
(`batch_peak_stage`), or another mark, to say a record still stands.

**Who reads whole rows.** #4271's 376 whole-row selects were those of one
statement in the profiled pass; on this build that statement runs 363
times, and a second form of it, joined to the members, 178 times. The
callers of all 541, N = 20, whole pass:

| function | selects | rows | reads the records |
| -- | -- | -- | -- |
| `batch_decisions.member_decisions` | 178 | 792 | yes |
| `known_species.batch_species_for` | 178 | 0 | yes |
| `batch_peaks_controller._recompute_consensus_chunk` | 66 | 9,574 | yes, and writes |
| `batch_propagation._write_measured_members` | 40 | 27,584 | no |
| `batch_peaks_controller.fold_sample_into_batch_peaks` | 20 | 47,382 | no |
| `batch_untargeted._apply_search_rows` | 20 | 1,793 | no |
| `batch_stages.stamp_versions` | 8 | 22,840 | yes, and writes |
| `batch_known_species._load_batch` | 2 | 5,710 | yes |
| `batch_series._write_records` | 2 | 5,710 | yes, and writes |
| `batch_search_records.write_anchor_records` | 2 | 3,798 | yes, and writes |
| 25 more, once each | 25 | 60,842 | 18 do |

A whole pass reads 186,025 rows this way, 65 times each batch peak. 54 % of
them (100,499) are for callers that read no record. The callers by name, and
what each needs, are
[#4415](https://github.com/ultra-trace-systems/mascope/issues/4415).

**Not measured.** A batch whose samples have runs of their own: the demo's
were folded without one, so the level stage states no
`identification_level`, and such a batch has one more record per batch peak
to write and stamp. Other batches, and TOF data. The bytes: #4271 has those.

### 10.2 Room for the members' updates (MAS-1931)

[#4272](https://github.com/ultra-trace-systems/mascope/issues/4272) found
that only 10 to 19 % of a whole pass's updates of a member's row
(`batch_peak_occurrence`) are made in place. The others write
the row somewhere else, with a new entry in each of its indexes. An update is in
place when it changes no indexed column and its page has room for the new
version. A fillfactor below 100 leaves that room when a row is first
written. The table sets none, which is 100; `batch_peak` has 70.

**How it was measured.** The uronium batch on develop at `d1366eecb`, so
with the short mark of MAS-1920. One copy per run, the fillfactor set while
the table was empty, then a whole pass from nothing and a fold-in, with
`storage.py` around each (`tooling/assignment_perf/README.md`, "What is on
disk"). Each run had a Postgres 16 server of its own, with the dev stack's
settings, so the log is the run's alone. `pg_waldump` split it by table.
Every run of an N inserted and updated the same number of members.

**What each fillfactor gives.** Two figures in a cell are two runs. *Its
log* is the write-ahead log of the table and its indexes, without the full
page images, whose number depends on when a checkpoint falls. *All log* is
every table's, images included. MB are 2^20 bytes.

| N | fillfactor | in place: whole | in place: fold-in | heap MB, whole | indexes MB, whole | both MB, after the fold-in | its log MB, whole | its log MB, fold-in | its page images MB, whole | all log MB, whole | all log MB, fold-in |
| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |
| 4 | 100 | 36 % | 16 % | 2.4 | 0.8 | 4.0 | 7.1 | 1.9 | 0.0 | 34 | 40 |
| 4 | 90 | 43 % | 29 % | 2.5 | 0.8 | 4.0 | 6.8 | 1.7 | 0.0 | 34 | 40 |
| 4 | 80 | 49 % | 41 % | 2.5 | 0.8 | 4.2 | 6.5 | 1.7 | 0.0 | 33 | 39 |
| 4 | 70 | 57 % | 49 % | 2.6 | 0.8 | 4.3 | 6.2 | 1.6 | 0.0 | 33 | 39 |
| 4 | 60 | 64 % | 58 % | 2.8 | 0.8 | 4.5 | 5.9 | 1.5 | 0.0 | 32 | 39 |
| 4 | 50 | 73 % | 65 % | 3.0 | 0.7 | 4.8 | 5.6 | 1.4 | 0.0 | 32 | 38 |
| 20 | 100 | 13 %, 16 % | 16 %, 17 % | 10.7, 10.9 | 4.2, 3.8 | 15.0, 15.2 | 43.8, 42.9 | 1.9, 2.2 | 6.1, 7.3 | 97, 97 | 72, 75 |
| 20 | 90 | 37 % | 45 % | 12.0 | 3.9 | 16.0 | 38.5 | 1.6 | 6.4 | 92 | 71 |
| 20 | 80 | 45 %, 42 % | 73 %, 67 % | 12.8, 13.0 | 3.9, 3.7 | 16.8, 16.7 | 36.5, 37.0 | 1.4, 1.4 | 6.1, 8.1 | 89, 92 | 71, 72 |
| 20 | 70 | 55 %, 56 % | 55 %, 53 % | 13.8, 14.0 | 3.6, 3.7 | 17.9, 18.7 | 34.0, 33.9 | 1.8, 2.0 | 5.8, 7.3 | 87, 88 | 74, 75 |
| 20 | 60 | 65 % | 60 % | 14.5 | 3.5 | 19.0 | 31.8 | 1.6 | 7.1 | 85 | 72 |
| 20 | 50 | 74 % | 68 % | 16.0 | 3.5 | 20.5 | 30.0 | 1.5 | 6.4 | 83 | 72 |
| 80 | 100 | 3 % | 35 % | 38.5 | 14.5 | 53.0 | 178.4 | 1.6 | 82.9 | 332 | 129 |
| 80 | 70 | 55 % | 76 % | 49.7 | 13.6 | 63.5 | 131.7 | 1.2 | 80.3 | 283 | 129 |

- **Whole pass.** The share rises with every step down. At 100 it falls as
  the batch grows, 36 to 13 to 3 % at N = 4, 20 and 80; at 70 it stays at
  55 to 57 %.
- **The table.** At N = 20 and fillfactor 50 the heap is 1.5 times its size
  at 100, not twice, because the updates use the room. From 100 to 70 the
  table and its indexes after a whole pass grow by 16 and 20 % in the two
  pairs of runs at N = 20, and by 19 % at N = 80. The indexes alone shrink a
  little.
- **The log of a whole pass.** From 100 to 70 the table's own log, page
  images left out, falls by about a fifth at N = 20 and a quarter at N = 80.
  All of the whole pass's log, images included, falls by about 10 and 15 %.
  At N = 20 most of the rest is the batch peaks' rows.
- **The log of a fold-in.** No change beyond what two runs differ by. The
  table and its indexes write 4 to 8 % of it, with the page images counted on
  both sides. The table above has no column for a fold-in's page images: they
  are 0.3 to 0.4 MB at N = 4, 1.7 to 4.0 at N = 20, and 8.0 and 8.5 at N = 80.
- **Fold-in.** Its share is not in the order of the fillfactor at N = 20: 80
  reads higher than 70 in both runs of each. In the runs at 80 a vacuum had
  cleaned the table near the end of the whole pass, and the new members went
  into pages it already had. At 70 the vacuum came during the fold-in, and
  the table grew. So a fold-in's share depends on when the table was last
  vacuumed as well as on the fillfactor.

**Which updates can never be in place.** A trigger recorded the columns each
update changed, in the second run at N = 20 and fillfactor 100:

| what the update changes | whole | fold-in |
| -- | -- | -- |
| the reading and its mark (`batch_written`), not the level | 23,719 | 1,237 |
| the stated level alone (`level`, `level_by`, its two lines) | 36,489 | 1,786 |
| both | 452 | 18 |
| neither: the tier alone | 471 | 7 |
| **all** | **61,131** | **3,048** |
| of these, changing an indexed column | 3,575 (5.8 %) | 177 (5.8 %) |
| - `owner_batch_peak_id` | 3,497 | 173 |
| - `target_compound_id` | 78 | 4 |
| - `peak_assignment_id`, `sample_item_id`, `batch_peak_id` | 0 | 0 |

So 94 % of the updates could be in place, and at 100 it is the room on the
page that holds them back, not the indexes. Nearly all of those that change
an indexed column set or clear the main peak of an isotope line.

**Not measured.** Time. A table that already holds rows: a fillfactor acts
on pages written after it is set, so an existing table keeps its full pages
until it is rewritten. Reading the larger table. Fillfactors other than 100
and 70 at N = 80. A batch whose samples have runs of their own, where
`peak_assignment_id` is set and a deleted run clears it, which changes an
indexed column. Other batches, and TOF data.
