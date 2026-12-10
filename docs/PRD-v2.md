# GPU Slot v2 — PRD
Hosted GPU access broker: guests request time, the admin approves, guests' AI agents get a time-boxed API key and run jobs on the A100.

Status: draft for review · Owner: Aman · Date: 2026-12-10

---

## 1. Problem
One A100 (40 GB) is shared by many people. Today access means handing out Jupyter credentials, which cannot be scoped, timed or revoked per person, and nobody knows who is using the GPU or when it will be free. Visitors increasingly work through AI agents that need a programmatic, revocable key rather than a password.

## 2. Goals
1. **Everything runs on the GPU server.** Nothing runs on the admin's laptop. The only thing anyone needs is a URL.
2. **Admin** logs in, reviews access requests, approves a time window, can stop anyone at any time.
3. **Guests** sign in without an account, request access (purpose, hours, preferred time), and receive an **API key** once approved.
4. **A guest's AI agent** uses that key to run tasks on the server — only during the approved window.
5. **Time is enforced.** At the end of a window, if a job is still running the guest is asked: *extend* or *leave*. Leave (or no answer) → job stopped → next guest in the queue is activated automatically.
6. **Fair and visible.** Queue, who has the GPU now, and when it frees up are visible to everyone.

## 3. Non-goals (v1)
- Multiple GPUs or multiple servers (design for it, build for one A100).
- Billing or payments.
- Strong multi-tenant isolation beyond what Linux users + cgroups give (see Risks).
- Guest web IDE or notebooks (agents use the API only).
- Public self-signup with no admin gate.

## 4. Users
| Role | Who | Auth |
|---|---|---|
| **Admin** | Aman | Username + password (hashed, set via env at deploy), session cookie; TOTP optional later |
| **Guest** | Classmates, visitors | "Continue as guest": name + email (+ optional invite code). Email is the identity for notifications. No password |
| **Agent** | Guest's AI agent | `Authorization: Bearer <api key>`, bound to one lease |

## 5. Core concepts
- **Request** — guest asks for N hours, with a purpose and optional preferred start. States: `PENDING → APPROVED | DENIED | CANCELLED`.
- **Lease** — an approved, scheduled window `[start, end)` on the GPU. States: `QUEUED → ACTIVE → GRACE → ENDED` (or `REVOKED`). One ACTIVE lease per GPU at a time.
- **API key** — created at approval, shown once, stored hashed. Only *works* while its lease is ACTIVE/GRACE. Revoked at ENDED.
- **Job** — a command the agent submits within an active lease. States: `RUNNING → SUCCEEDED | FAILED | KILLED`.

## 6. Lifecycle

```
Guest request ──► Admin approves (can edit hours / start) ──► Lease QUEUED
                                                              │ start time reached AND GPU free
                                                              ▼
                                                      Lease ACTIVE  (key starts working)
                                                              │ T-10 min: warn agent + guest
                                                              ▼ end time
                                          no job running ─────┴───── job still running
                                                │                          │
                                                ▼                          ▼
                                             ENDED                    GRACE (10 min)
                                   (key dead, next lease starts)   ask guest: Extend / Leave
                                                                    │ Extend            │ Leave / no answer
                                                                    ▼                   ▼
                                                   next guest waiting?             SIGTERM → 30 s → SIGKILL
                                                  no → auto-extend (cap)            clean up, key dead
                                                  yes → needs admin OK              next lease ACTIVE
```

Rules:
- **Extension** is offered in fixed steps (default +1 h, max 2 extensions). If nobody is queued, it is granted automatically. If someone is waiting, it goes to the admin as a one-tap approve/deny; no reply within the grace period counts as *Leave*.
- **Default is Leave.** Silence never keeps the GPU.
- **Hand-off** is automatic: when a lease ends, the scheduler activates the next approved lease whose start time has passed.
- **Admin** can end any lease immediately (kill + revoke).

## 7. Functional requirements

### 7.1 Admin web app (login required)
- Inbox of pending requests: approve (optionally change hours/start), deny with reason.
- Live board: current lease, running jobs with GPU/memory use, queue, countdown.
- Actions: end lease now, kill job, revoke key, grant extension, block a guest.
- Audit log: who requested, approved, ran what, when, how it ended.
- Settings: max hours per request, max extensions, grace length, guest invite code on/off.

### 7.2 Guest web app (no password)
- Landing: GPU status (free / busy until HH:MM IST) and public queue (names only as first name + initial).
- Request form → status page (pending / approved / denied) reachable by a private link emailed to them.
- On approval: API key shown once, with a copy button and a ready-to-paste snippet for their agent.
- During the lease: countdown, job list with logs, **Extend / Leave** prompt in the grace period, "End now".

### 7.3 Agent API (key-authenticated, JSON over HTTPS)
| Endpoint | Purpose |
|---|---|
| `GET /v1/lease` | Current lease, seconds remaining, state |
| `POST /v1/jobs` | Submit `{command, env?, cwd?}`; runs in the lease sandbox |
| `GET /v1/jobs`, `GET /v1/jobs/{id}` | Status, exit code, GPU memory |
| `GET /v1/jobs/{id}/logs?since=` | Stream or poll stdout/stderr |
| `POST /v1/jobs/{id}/kill` | Stop own job |
| `POST /v1/files` · `GET /v1/files/{path}` | Upload inputs / fetch outputs in the lease workspace |
| `POST /v1/lease/extend` | Agent-initiated extension request (same rules as §6) |
| `GET /v1/events` | Warnings (`ending_soon`, `grace_started`, `extended`, `ended`) so the agent can checkpoint and react |

Errors are explicit and machine-readable (`lease_not_active`, `lease_ended`, `quota_exceeded`) so an agent can act on them. A one-page `AGENTS.md`/snippet the guest pastes into their agent explains the API.

### 7.4 Enforcement (the part that matters)
- Each lease gets its **own Linux user and workspace directory** (`/workspace/leases/<id>`); jobs run as that user, in their own process group.
- Limits per lease: wall-clock, CPU/RAM (cgroup if available, `ulimit` otherwise), disk quota on the workspace, no access to other leases' directories or to the admin app's data.
- Network egress policy configurable (default: allow, since agents need pip/HF downloads; can lock down).
- Timer is **server-side**; the guest's clock and the agent's cooperation are never trusted.
- Kill = SIGTERM the process group, 30 s, then SIGKILL; verify nothing owned by the lease user survives; wipe or archive the workspace per setting (default: keep outputs 24 h for download, then delete).

### 7.5 Notifications
Email (SMTP) and in-app: request received/approved/denied, 10 min warning, grace-period prompt, ended. Agent gets the same via `/v1/events`.

## 8. Architecture (all on the server)
- One **backend service** (reuse GPU Slot's Spring Boot + PostgreSQL design, or a lighter stack if Java/Postgres cannot be installed — see Open questions) plus a **job runner** that manages Linux users, process groups and the lease timer.
- Database: Postgres (preferred) or SQLite; the existing exclusion constraint already prevents overlapping leases.
- Existing **GPU agent** is folded in as a local metrics collector; no external push needed.
- Frontend: the React app served as static files by the backend.
- Public access: through a tunnel to a **stable URL** (named Cloudflare tunnel; the current ngrok link is over its bandwidth cap and quick Cloudflare URLs change on restart). Run under a supervisor so it survives restarts.
- Security: HTTPS only, keys hashed (SHA-256) at rest, rate limits, admin login throttling, audit log append-only.

## 9. Success metrics
- Hand-off gap between consecutive leases < 60 s.
- 100 % of expired leases fully stopped (no surviving processes) — checked by an automated sweep.
- Zero jobs running outside an active lease.
- Median request-to-approval time visible to admin; GPU utilization during booked time ≥ 60 %.

## 10. Risks & decisions needed
1. **Arbitrary code from strangers on a college server.** This is the biggest risk. Needs confirmation that college policy allows external users, plus a decision on isolation level. The server is a Docker container where everything runs as root; per-lease Linux users are a *convenience boundary*, not a hard sandbox.
2. **The GPU is shared with other containers.** We can schedule only our own users. Other tenants' jobs (currently ~26 GB, high utilization) can slow or starve guests; GPU memory cannot be capped per lease without MPS/MIG. Set expectations: "time slot" ≠ "dedicated GPU".
3. **Disk is 97 % full** (53 T of 56 T). Needs workspace quotas and cleanup, or jobs will fail.
4. **Credential hygiene.** The Jupyter password appears in PID 1's command line and has been pasted in chat; rotate it. Admin password for this app must come from a secret, not source.
5. **Availability.** If the tunnel or container restarts, guests lose access mid-lease; leases must survive restarts (state in DB, runner reconciles on boot).
6. **Abuse** (crypto-mining, scanning from the server): egress controls, per-lease limits, audit log, instant revoke.

## 11. Phases
| Phase | Scope | Done when |
|---|---|---|
| **0 — Feasibility** (½ day) | On the server: check Java/Postgres/Node availability, ability to create users and cgroups, stable tunnel option, outbound email | Written go/no-go and stack choice |
| **1 — Core** | Admin login, guest request/approve, lease scheduler, key issue/revoke, job submit/logs/kill, lease timer + hard stop + hand-off | Two guests run sequential jobs; second starts automatically when first ends |
| **2 — Grace flow** | Warnings, extend/leave prompt, admin extension approval, events API | Running job at expiry produces the prompt; Leave stops it and hands off |
| **3 — Hardening** | Per-lease users/quotas, egress policy, audit log, restart recovery, rate limits | Kill-sweep test and restart test pass |
| **4 — Polish** | Email, agent snippet/AGENTS.md, dashboard, deployment as a supervised service | Fresh guest can go request → run job with no help |

## 12. Open questions
1. Is hosting external guests allowed on this server (college policy)? Who else has access to the container?
2. Can I install and run Postgres/JDK on the server (non-root-in-container? it is root), and is a process supervisor available? If not, SQLite + a single-binary/Node/Python service is the fallback.
3. Guest identity: open "continue as guest" with email only, or require an invite code from you?
4. Default and max lease length, and extension step/cap?
5. When someone is queued and a guest asks to extend: should you approve each time, or should it be automatic up to a cap?
6. Should agents be allowed arbitrary shell commands, or only a restricted set (e.g. run a Python script, install packages)? Arbitrary shell is far simpler and far riskier.
7. Email provider for notifications (SMTP account), or in-app only for v1?
8. Is a stable public hostname available (own domain on Cloudflare), or must we live with a `trycloudflare.com` URL?
