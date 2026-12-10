# Bug log

Real defects found while building and hardening GPU Slot v2: what went wrong, how it was found, how it was fixed. Each one has a regression test or a property that would catch it.

| # | Bug | Found by | Fix |
|---|---|---|---|
| 1 | **One-time API key vanished from the page** a few seconds after the guest revealed it (the page redrew every 3 s and replaced the DOM). The key is never shown again, so the guest would have lost it. | Browser check | The key lives in memory until the page changes (`revealed`). |
| 2 | **Redraws ate clicks**: rebuilding the page every poll invalidated buttons mid-click. | Browser check | Redraw only when the data changed (a signature of everything except the clock). |
| 3 | The request form silently refused small hour values (hard-coded `min=0.25` while the server allowed less). | Browser check | The form takes its limits from the server. |
| 4 | **An approved guest who never showed up blocked present guests** from using the GPU. | Test | Approved slots reserve nothing until the guest opens their page (claim). Unclaimed ones expire. |
| 5 | **Kill escalation lived in memory timers**: a server restart in the 30 s between SIGTERM and SIGKILL let a stubborn job survive. | Audit | `kill_at` is stored in the database; every tick escalates overdue kills. |
| 6 | **Jobs that finished while the server was restarting were recorded as FAILED** (exit code lost). | Audit | The job wrapper writes its exit code to a file; unknown is reported as `FINISHED`, not guessed. |
| 7 | **Admin login lockout was per-IP**; behind a tunnel the IP can be forged, so guessing was free. | Audit | Added a global attempt limit. |
| 8 | **The test suite could have killed a live guest's job.** Cleanup in server-side tests used the same `gs<N>` user names as live leases. | Reading the plan before staging on the live server | `GS_USER_PREFIX` (tests use `gt<N>`), and tests load their environment from `conftest.py` before any import. |
| 9 | **Upload path check had a race**: a symlink swapped in mid-request could make the root server write outside the workspace. | Audit | File transfers run as the lease user, so the OS decides, not just a path check. |
| 10 | **"Up next" showed two guests in the same hour.** A stored start time is only "not before"; the real start is when the holder finishes. | Screenshot of the new calendar | `schedule()` estimates real start times; used by the public page, the guest page, the admin board and the calendar file. |
| 11 | **Property tests missed a seeded scheduler bug** (two guests holding the GPU) in 150 random runs: most random steps did nothing. | Mutation check of the tests themselves | Rules only fire when they can act (`precondition`), boundary times (599/600/601 s), and rules for "job still running at expiry" and "job ends during grace". The same bugs are now caught. |

## What the property tests promise
After every step of a random sequence of approvals, claims, jobs, extensions, leaves, cancellations and clock jumps:
one holder at a time; jobs only run inside their lease; no queued job outlives its lease; the GPU never idles while a present guest waits; only claimed guests hold it and never before their start; an expired slot is never still active; grace exists only for a running job and silence ends it.
