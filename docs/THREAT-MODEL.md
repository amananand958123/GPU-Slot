# Threat model

**What we protect:** the GPU box and the other work on it, other guests' data, the admin session, and fair use of the GPU.
**Who we do not trust:** guests (they run arbitrary code as an unprivileged Linux user), the internet (public tunnel), and their AI agents.
**Who we trust:** the admin, the host OS and the container runtime.

| Threat | Mitigation | Residual risk |
|---|---|---|
| Guest runs code on the host | Per-lease unprivileged Linux user, private workspace (`chmod 700`), low priority, process/file-size limits | Shared kernel: a kernel exploit escapes. No containers or VMs here |
| Guest reads other guests' files | Separate users and workspaces; file API runs as that user | Guests can list processes and read their command lines (no PID namespace). **Never put secrets in process arguments on this host** |
| Guest uses the box for crypto-mining | Watchdog kills known miner process names; logs outbound connections and flags mining-pool ports; admin gets a push | Renamed binaries and unusual ports are not caught. Egress is open (no firewall tooling) |
| Resource abuse (RAM, disk, log flood, fork bomb) | `prlimit` + watchdog (RAM, workspace size, log size); jobs stopped and logged | Caps are enforced within seconds, not by the kernel. GPU memory cannot be capped per guest |
| Guest keeps the GPU past their time | Server-side timer; grace period; silence ends it; SIGTERM then SIGKILL stored in the DB; orphan sweep | A guest-owned daemon that escapes its process group is swept by user name, within ~10 s |
| Admin password guessing | Per-IP and global throttle, scrypt hash, optional TOTP | Behind a tunnel the client IP can be forged; the global limit covers that |
| Stolen API key | Key works only during the lease; admin can reissue (old key dies at once); per-key rate limit; actions audited | A leaked key is valid until reissued or the lease ends |
| Spam requests | Honeypot, per-IP rate limit, pending cap, blocked emails, acceptable-use stamp | Determined spammers with many IPs can fill the pending queue (cap protects the rest) |
| XSS in the UI | All values escaped; no inline script; CSP `script-src 'self'`; `frame-ancestors 'none'` | Inline styles are allowed (`style-src 'unsafe-inline'`) |
| Tampering with the audit log | Hash chain, verified on demand | Whole-database access can rebuild the chain |
| Data loss | Hourly SQLite backups (48 kept), restored automatically if the DB is missing; exit codes survive restarts | Backups live on the same network filesystem |
| App hangs or lease timer dies | `/healthz` fails if the timer stopped; `watch.sh` alerts and restarts the app; `run.sh` restarts crashes | If the whole container stops, `start.sh` must be called |
