# Design decisions

**1. Python + SQLite for v2, not Spring Boot (v1).** v2 has to run on the GPU box itself, which has no Java, Node, Postgres or systemd, and a guest-facing service there should be one process with no extra moving parts. SQLite in WAL mode gives transactions and one-file backups; the access pattern is a handful of writes a minute. v1 stays as the booking design (database-enforced no-overlap, fair share). Revisit if the control plane moves off the box or needs several writers.

**2. The timer is the database, not memory.** The lease clock is a 2-second `tick()` over rows (`end`, `grace_until`, `kill_at`). Nothing important lives in a thread or timer object, so a restart changes nothing about who holds the GPU or when a job is killed. Cost: up to 2 s of lag. Property tests drive this with a fake clock.

**3. Claim before start.** Approval reserves nothing until the guest opens their private page. Otherwise a no-show blocks people who are present. Unclaimed slots expire after an hour (adjustable). Waiting for the GPU is not charged to the guest's time.

**4. rlimits and a watchdog, not cgroups.** The container has no writable cgroups, PID namespaces or firewall tooling. Per-lease Linux users, `prlimit` (processes, file size), `nice`, and a watchdog (log size, disk, RAM, miner names, mining-pool connections) are what is possible. Honest limits: guests can see other processes, egress is open, and CPU/RAM caps lag by seconds. See THREAT-MODEL.md.

**5. Files go through the lease user.** The API copies files with `cat`/`tar` run as the guest's Linux user, so OS permissions apply and a swapped symlink cannot make the root process touch other paths.

**6. Jobs are fire-and-forget before the slot starts.** The key works for submitting jobs as soon as the slot is claimed; they are stored as `QUEUED` and `tick()` launches them when the lease turns `ACTIVE`. Agents do not have to be online at the right minute. Pausing (kill switch) stops launches, not running jobs.

**7. Hash-chained audit log.** Each row hashes the previous row, so editing or deleting a middle row is detectable. It does not stop someone with the whole database from recomputing the chain; keep the latest hash elsewhere if that matters.

**8. One stdlib file for SDK, CLI and MCP.** Agents are the users. A zero-dependency file can be copied anywhere and gives scripts, shells and MCP clients the same behaviour.

**9. Strict CSP by splitting the UI into files.** No inline scripts means `script-src 'self'`, so an injected `<script>` or handler would not run. The page still escapes every value it renders.
