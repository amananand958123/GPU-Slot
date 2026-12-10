# GPU Slot v2: server (live)

Hosted access broker for a shared GPU. Guests request time, the admin approves, and the guest's AI agent gets a **time-boxed API key** to run jobs on the server. When time is up with a job still running, the guest is asked to **extend or leave**; leaving (or silence) stops the job and the next guest starts automatically.

Python 3.12 · FastAPI · SQLite · one process · no build step (the UI is a single static page).

## How a lease works
`request → approved → (guest opens their page = claims it) → ACTIVE → ending soon → GRACE (job still running) → extend | leave → ENDED → next lease`

- The **timer lives on the server**. Nothing trusts a client clock.
- Approved slots **reserve nothing until claimed**, so a no-show cannot block someone who is present. Time spent waiting for the GPU is not charged.
- Each lease runs as its **own Linux user** (`gs<id>`), low priority, with caps: 2048 processes, 100 GB per file, 200 GB workspace, 300 GB RAM, 256 MB log. A watchdog stops jobs that exceed them, and sweeps leftover processes of finished leases (also after a server restart).
- File transfer through the API runs **as the lease user**, so a symlink trick cannot make the root server touch files outside the workspace.
- Job exit codes are written to a file, so jobs that outlive a server restart still report the truth.

## Admin
Sign in at `/#/admin`: approve/deny, end a slot, **+/-30 min**, **reissue a lost key**, **block** an email, kill a job, change limits (Settings), audit log. Optional 2FA and hashed password:
```bash
python app.py hashpw      # prints GS_ADMIN_PASSWORD_HASH=...   (put it in .env instead of GS_ADMIN_PASSWORD)
python app.py totp-new    # prints GS_ADMIN_TOTP=...           (add to an authenticator app, then to .env)
```

## Run
```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
GS_ADMIN_PASSWORD=change-me venv/bin/python -m uvicorn app:app --port 8100     # dev: no isolation
```
Production on the GPU box (root): `deploy/run.sh` (restart-on-crash, reads `.env`, enables isolation, hourly DB backups to `/workspace/gpu-slot/backups`, restored automatically if the DB is gone), `deploy/start.sh` (idempotent start of app + zrok), `deploy/start-zrok.sh` (backup tunnel on a reserved name).

| Setting (env) | Default |
|---|---|
| `GS_ADMIN_PASSWORD` / `GS_ADMIN_PASSWORD_HASH`, `GS_ADMIN_TOTP` | required / optional |
| `GS_ISOLATE=1`, `GS_USER_PREFIX` | per-lease Linux users (needs root) |
| `GS_SMTP_HOST/PORT/USER/PASSWORD/FROM`, `GS_ADMIN_EMAIL`, `GS_PUBLIC_URL` | email alerts; off until `GS_SMTP_HOST` is set |
| `GS_MAX_PROCS`, `GS_MAX_FILE_GB`, `GS_MAX_DISK_GB`, `GS_MAX_RAM_GB`, `GS_MAX_LOG_MB` | per-lease caps above |
| max/min hours, extension step and count, grace, warning, claim window, pending cap | editable at runtime in the admin Settings |

## Test
```bash
pip install -r requirements-dev.txt && python -m pytest -q     # 26 tests, ~7 s, no root needed
```
On the server as root, `GS_ISOLATE=1 GS_USER_PREFIX=gt python -m pytest` also runs the isolation test (the `gt` prefix keeps tests away from live `gs<N>` users).

## Known limits
- PID namespaces and firewall rules are not available in this container, so guests can see other processes (including PID 1's command line) and egress is open. **Never put secrets in a process's arguments** on the host; rotate the Jupyter password and start it from a file.
- No cgroups here, so CPU/RAM caps are enforced by a watchdog (seconds of lag), not the kernel.
- GPU memory cannot be capped per lease, and the GPU is shared with jobs outside this system.
- Tunnel URLs: use the reserved zrok name as the stable link.
