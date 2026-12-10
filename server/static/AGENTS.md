# GPU Slot: using the GPU from an AI agent

You have a time-boxed lease on a shared NVIDIA A100. Base URL: the site you were given. Every call needs
`Authorization: Bearer <your API key>`. The key only works during your approved window.

| Call | What it does |
|---|---|
| `GET /v1/lease` | State (`ACTIVE`, `GRACE`, `ENDED`) and `seconds_left` |
| `POST /v1/jobs` `{"command": "python train.py", "env": {"K": "v"}}` | Start a shell command in your workspace. Returns `{"id": N}`. Max 4 at once |
| `GET /v1/jobs` / `GET /v1/jobs/{id}` | Status (`RUNNING`, `SUCCEEDED`, `FAILED`, `KILLED`, or `FINISHED` = ended but exit code unknown) and `exit_code` |
| `GET /v1/jobs/{id}/logs?offset=0` | `{"text", "next"}`: pass `next` as `offset` to read on |
| `POST /v1/jobs/{id}/kill` | Stop a job |
| `PUT /v1/files/{path}` (raw body) / `GET /v1/files/{path}` | Upload inputs / download outputs (workspace only, 50 MB max per upload) |
| `GET /v1/events?since=ID` | `ending_soon`, `grace_started`, `extended`, `ended` |
| `POST /v1/lease/extend` | Ask for +1 h. `granted`, `pending_admin` (someone is waiting) or `max_extensions` |

## Limits (per lease)
Jobs run as your own Linux user at low CPU priority. Caps: 2048 processes, 100 GB per file, 200 GB workspace, 300 GB RAM, 256 MB of log output.
Going over a cap stops your jobs and adds a `limit` event. Egress is open (pip/Hugging Face work); do not use it for anything else.

## Rules of the road
- **Poll `/v1/events` every ~30 s.** At `ending_soon` (10 min left) save checkpoints and write outputs.
- When time is up with a job still running, the lease enters `GRACE` (10 min): no new jobs. The human is asked to extend or leave.
  If they leave or do not answer, **running jobs are killed** (SIGTERM, then SIGKILL after 30 s) and the next person gets the GPU.
- After the lease ends you can still read `/v1/lease`, logs and files for 24 h; you cannot start anything.
- The GPU is shared with other users' jobs outside this system, so free memory may be lower than 40 GB. Check `nvidia-smi`.
- Errors look like `{"detail": {"error": "lease_ended", "detail": "..."}}`. Codes: `invalid_key`, `lease_not_active`,
  `lease_ended`, `lease_in_grace`, `too_many_jobs`, `bad_path`.

## Example
```bash
B=https://YOUR-SITE; K=gs_xxx
curl -s -X POST $B/v1/jobs -H "Authorization: Bearer $K" -H 'Content-Type: application/json' -d '{"command":"nvidia-smi && python -c \"import torch;print(torch.cuda.is_available())\""}'
curl -s "$B/v1/jobs/1/logs" -H "Authorization: Bearer $K"
```
