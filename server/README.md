# GPU Slot v2: server (live)

Hosted access broker for a shared GPU. Guests request time, the admin approves, and the guest's AI agent gets a **time-boxed API key** to run jobs on the server. When time is up with a job still running, the guest is asked to **extend or leave**; leaving (or silence) stops the job and the next guest starts automatically.

Python 3.12 · FastAPI · SQLite · one process · no build step. Why these choices: [docs/DECISIONS.md](../docs/DECISIONS.md). Security: [docs/THREAT-MODEL.md](../docs/THREAT-MODEL.md). Bugs found along the way: [docs/BUGS.md](../docs/BUGS.md).

## How a lease works
```mermaid
stateDiagram-v2
    [*] --> PENDING: guest requests
    PENDING --> QUEUED: admin approves
    PENDING --> [*]: denied / cancelled
    QUEUED --> ACTIVE: guest opened their page (claimed) and the GPU is free
    QUEUED --> REVOKED: cancelled / blocked / never claimed
    ACTIVE --> ACTIVE: extended
    ACTIVE --> GRACE: time is up, a job still runs
    ACTIVE --> ENDED: time is up, nothing running / guest leaves / admin ends
    GRACE --> ACTIVE: extended
    GRACE --> ENDED: guest leaves, job finishes, or silence for the grace period
    ENDED --> [*]
```
- The **timer lives on the server** (a 2 s tick over database rows). Nothing trusts a client clock, and a restart changes nothing.
- Approved slots **reserve nothing until claimed**, so a no-show cannot block someone present. Waiting for the GPU is not charged. Times shown are estimates that never overlap.
- **Fire and forget:** once claimed, the key can already submit jobs. They are stored as `QUEUED` and start by themselves when the slot begins.
- Each lease runs as its **own Linux user** (`gs<id>`), low priority, with caps: 2048 processes, 100 GB per file, 200 GB workspace, 300 GB RAM, 256 MB log. A watchdog stops jobs that exceed them, kills known crypto-miners, logs outbound destinations and flags mining-pool ports.
- Files move through the API **as the lease user**, so a symlink trick cannot make the root server touch other paths.

## For agents
`GET /AGENTS.md` on the site is the full API for an agent. Or use the client in [../sdk](../sdk) (Python SDK, CLI and an MCP server in one stdlib file):
```bash
export GPUSLOT_URL=https://your-site GPUSLOT_KEY=gs_...
python gpuslot.py run "python train.py" --wait     # streams the log, exits with the job's exit code
python gpuslot.py mcp                              # MCP server on stdio for Claude Desktop / Claude Code / Cursor
```

## Admin
Sign in at `/#/admin`: approve/deny, end a slot, **+/-30 min**, **reissue a lost key**, **block** an email, kill a job, **pause new jobs and post a banner**, change limits (Settings), see each lease's network destinations, audit log with an integrity check. Optional 2FA and hashed password:
```bash
python app.py hashpw      # prints GS_ADMIN_PASSWORD_HASH=...   (put it in .env instead of GS_ADMIN_PASSWORD)
python app.py totp-new    # prints GS_ADMIN_TOTP=...           (add to an authenticator app, then to .env)
```

## Run
```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
GS_ADMIN_PASSWORD=change-me venv/bin/python -m uvicorn app:app --port 8100     # dev: no isolation
docker compose up                                                              # or: no GPU needed, the GPU card is just hidden
```
Production on the GPU box (root): `deploy/run.sh` (restart-on-crash, reads `.env`, isolation on, hourly DB backups, auto-restore if the DB is gone), `deploy/watch.sh` (health watcher: alerts and restarts a hung app), `deploy/deploy.sh` (swap in a staged version, restart only the app, **roll back by itself if the new version is not healthy**), `deploy/start.sh` (idempotent start of app + watcher + zrok), `deploy/start-zrok.sh` (backup tunnel on a reserved name).

| Setting (env) | Default |
|---|---|
| `GS_ADMIN_PASSWORD` / `GS_ADMIN_PASSWORD_HASH`, `GS_ADMIN_TOTP` | required / optional |
| `GS_ISOLATE=1`, `GS_USER_PREFIX` | per-lease Linux users (needs root) |
| `GS_SMTP_HOST/PORT/USER/PASSWORD/FROM`, `GS_ADMIN_EMAIL`, `GS_PUBLIC_URL` | email alerts; off until `GS_SMTP_HOST` is set |
| `GS_ADMIN_NTFY` | an [ntfy.sh](https://ntfy.sh) topic URL: phone push for new requests, extensions, limits, suspicious activity |
| `GS_METRICS_TOKEN` | bearer token for Prometheus scraping `/metrics` (otherwise admin cookie) |
| `GS_MAX_PROCS`, `GS_MAX_FILE_GB`, `GS_MAX_DISK_GB`, `GS_MAX_RAM_GB`, `GS_MAX_LOG_MB`, `GS_KEY_RATE` | per-lease caps above; API calls per minute per key (600) |
| max/min hours, extension step and count, grace, warning, claim window, pending cap | editable at runtime in the admin Settings |

Operations: `/healthz` (503 if the lease timer stopped), `/metrics` (Prometheus text), schema migrations run once per database (`PRAGMA user_version`), the audit log is hash-chained (`/api/admin/audit/verify`).

## Test
```bash
pip install -r requirements-dev.txt && python -m pytest -q     # ~50 tests incl. property-based scheduler tests, ~25 s, no root needed
```
The property tests drive random approve/claim/job/extend/leave/clock-jump sequences and check the scheduler's invariants after every step. On the server as root, `GS_ISOLATE=1 GS_USER_PREFIX=gt python -m pytest` also runs the isolation and miner tests (the `gt` prefix keeps tests away from live `gs<N>` users).

## Known limits
- PID namespaces and firewall rules are not available in this container, so guests can see other processes (including PID 1's command line) and egress is open. **Never put secrets in a process's arguments** on the host; rotate the Jupyter password and start it from a file.
- No cgroups here, so CPU/RAM caps are enforced by a watchdog (seconds of lag), not the kernel. GPU memory cannot be capped per lease (nvidia-smi reports host PIDs that do not map to container processes).
- The GPU is shared with jobs outside this system. Tunnel URLs: use the reserved zrok name as the stable link.
