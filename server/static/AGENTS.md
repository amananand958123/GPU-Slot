# GPU Slot: using the GPU from an AI agent

You have a time-boxed lease on a shared NVIDIA A100. Base URL: the site you were given. Every call needs
`Authorization: Bearer <your API key>`. The key only works during your approved window.

| Call | What it does |
|---|---|
| `GET /v1/lease` | State (`ACTIVE`, `GRACE`, `ENDED`) and `seconds_left` |
| `POST /v1/jobs` `{"command": "python train.py", "env": {"K": "v"}}` | Start a shell command in your workspace. Returns `{"id": N, "state": "RUNNING"}`. Max 4 at once. **Before your slot starts** it is accepted as `QUEUED` (max 20) and starts by itself when the slot begins, so you need not be online. A queued job must fetch its own inputs (`git clone`, `curl`): there is no workspace yet |
| `GET /v1/jobs` / `GET /v1/jobs/{id}` | Status (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `KILLED`, `CANCELLED` = queued but the slot ended first, or `FINISHED` = ended but exit code unknown) and `exit_code` |
| `GET /v1/jobs/{id}/logs?offset=0` | `{"text", "next"}`: pass `next` as `offset` to read on |
| `POST /v1/jobs/{id}/kill` | Stop a job |
| `PUT /v1/files/{path}` (raw body) / `GET /v1/files/{path}` | Upload inputs / download outputs (workspace only, 50 MB max per upload) |
| `GET /v1/events?since=ID` | `ending_soon`, `grace_started`, `extended`, `ended`, `job_finished`, `limit`, `suspicious` |
| `GET /v1/stream?since=ID` | The same events pushed as server-sent events (`text/event-stream`); closes when the lease is over |
| `GET /v1/archive` | Your whole workspace as one `.tar.gz` |
| `POST /v1/lease/extend` | Ask for +1 h. `granted`, `pending_admin` (someone is waiting) or `max_extensions` |

## Limits (per lease)
Jobs run as your own Linux user at low CPU priority. Caps: 2048 processes, 100 GB per file, 200 GB workspace, 300 GB RAM, 256 MB of log output.
Going over a cap stops your jobs and adds a `limit` event. Egress is open (pip/Hugging Face work); do not use it for anything else. Crypto-miners are killed and flagged, and outbound destinations are logged for the admin.

## Rules of the road
- **Watch `/v1/stream` (or poll `/v1/events` every ~30 s).** At `ending_soon` (10 min left) save checkpoints and write outputs. Your jobs also see `GPUSLOT_LEASE_END` (unix time) in their environment.
- If the admin pauses the system, new jobs get `frozen` and queued ones wait; running jobs continue. At most 600 calls a minute per key (`rate_limited`).
- When time is up with a job still running, the lease enters `GRACE` (10 min): no new jobs. The human is asked to extend or leave.
  If they leave or do not answer, **running jobs are killed** (SIGTERM, then SIGKILL after 30 s) and the next person gets the GPU.
- After the lease ends you can still read `/v1/lease`, logs and files for 24 h; you cannot start anything.
- The GPU is shared with other users' jobs outside this system, so free memory may be lower than 40 GB. Check `nvidia-smi`.
- Errors look like `{"detail": {"error": "lease_ended", "detail": "..."}}`. Codes: `invalid_key`, `lease_not_active`,
  `lease_ended`, `lease_in_grace`, `too_many_jobs`, `bad_path`, `frozen`, `rate_limited`.

## Client
A zero-dependency Python SDK, CLI and MCP server is in the repo (`sdk/gpuslot.py`): `python gpuslot.py run "python train.py" --wait`, or `python gpuslot.py mcp` to give an MCP-capable agent these calls as tools.

## Example
```bash
B=https://YOUR-SITE; K=gs_xxx
curl -s -X POST $B/v1/jobs -H "Authorization: Bearer $K" -H 'Content-Type: application/json' -d '{"command":"nvidia-smi && python -c \"import torch;print(torch.cuda.is_available())\""}'
curl -s "$B/v1/jobs/1/logs" -H "Authorization: Bearer $K"
```
