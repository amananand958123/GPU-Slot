# GPU Slot: build plan

Fair-share GPU booking for a shared lab server. Spring Boot backend, small agent on the GPU box, React dashboard, PostgreSQL.

**Resume claims this plan must back up:**
- Spring Boot REST API for **booking time slots** on a shared A100
- **Fair-share queue** prioritizing users by past usage
- **SQL constraints that prevent overlapping bookings**
- **Live `nvidia-smi` metrics** from a server agent, streamed over **WebSockets (STOMP)** to a React dashboard
- **`@Scheduled` jobs** that warn users and **flag unbooked GPU processes**

Estimated time: **7–9 days** part-time. You already have real data: your NSUT A100, which you can reach with `jrun`.

---

## 1. Stack

| Layer | Choice |
|---|---|
| Backend | Java 21, Spring Boot 3 (Web, Data JPA, Validation, WebSocket, Security) |
| API docs | springdoc-openapi (Swagger UI) |
| DB | PostgreSQL 16 + Flyway |
| Agent | ~50-line Python script (stdlib only) running on the GPU server |
| Frontend | React + Vite, `@stomp/stompjs`, Recharts |
| Tests | JUnit 5, Mockito, `@DataJpaTest` + Testcontainers |
| Build / run / CI | Maven, `docker-compose.yml` (app + Postgres), GitHub Actions running `mvn test` |

---

## 2. Domain model

```
AppUser   (id, username, role [USER|ADMIN], weekly_quota_hours)
Gpu       (id, server_name, index, uuid, model)          -- uuid links nvidia-smi processes to a GPU
Booking   (id, user_id, gpu_id, start_at, end_at,
           status [CONFIRMED|CANCELLED|COMPLETED], created_at)
WaitlistEntry (id, user_id, gpu_id, wanted_hours, requested_at)
UsageSample   (id, gpu_id, ts, util_pct, mem_used_mb, mem_total_mb, temp_c)
GpuProcess    (id, gpu_id, ts, pid, mem_used_mb, booking_tag nullable, flagged boolean)
```

All timestamps are `timestamptz`, stored in UTC and shown in IST only in the UI. Bookings around midnight break otherwise.

### The overlap constraint (your best SQL talking point)
```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE booking ADD CONSTRAINT no_overlap
  EXCLUDE USING gist (gpu_id WITH =, tstzrange(start_at, end_at, '[)') WITH &&)
  WHERE (status = 'CONFIRMED');
```
The **database** rejects overlapping confirmed bookings, even when two requests race. There is no `SELECT ... then INSERT` race in Java. The range lives only inside the constraint, so Hibernate maps two plain `Instant` fields and never sees a range type.

The service catches `DataIntegrityViolationException` (Postgres SQLState `23P01`) and returns **409 Conflict**. `[)` means a booking ending at 12:00 and one starting at 12:00 do not overlap.

---

## 3. Package layout

```
com.gpuslot
 ├─ controller  BookingController, GpuController, AgentController, WaitlistController
 ├─ service     BookingService, FairShareService, MetricsService, QuotaJobs
 ├─ repository  ...one per entity
 ├─ entity / dto / exception (GlobalExceptionHandler)
 └─ config      WebSocketConfig (STOMP), SecurityConfig (session login + agent-token filter)
```

---

## 4. REST + WebSocket API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/gpus` | GPUs with current status + current booking |
| GET | `/api/bookings?gpuId=&from=&to=&page=&size=` | calendar view, paginated (`Pageable`) |
| POST | `/api/bookings` | book a slot (409 on overlap, 422 over weekly quota) |
| DELETE | `/api/bookings/{id}` | cancel → freed slot goes to the waitlist |
| POST | `/api/waitlist` | join the queue for the next free slot |
| GET | `/api/users/me/usage` | hours used this week vs quota |
| POST | `/api/agent/metrics` | agent pushes a sample (auth: `X-Agent-Token` header) |
| WS | `/ws` → subscribe `/topic/gpu/{id}` | live metrics to the dashboard |
| WS | `/user/queue/alerts` | per-user messages ("your slot ends in 10 min", "you got a slot") |

### Avoid the N+1 query (a deliberate Hibernate talking point)
The booking list shows each booking's user and GPU name. With default lazy loading, Hibernate runs one query for the page and then one per row for its user and GPU. Write it naively first, turn on `spring.jpa.show-sql=true`, see the extra queries, then fix it:
```java
@EntityGraph(attributePaths = {"user", "gpu"})
Page<Booking> findByGpuIdAndStartAtBetween(Long gpuId, Instant from, Instant to, Pageable p);
```
Screenshot the before/after query logs for the README.

---

## 5. The interesting parts

### 5a. Who owns a GPU process on your server?
On a shared Jupyter server, everyone's jobs usually run as **one Linux account** (`root` or `jovyan`), so `ps -o user=` cannot tell people apart. Inside a container, the PIDs `nvidia-smi` reports may not exist in the container at all.

So the design works at two levels:
- **GPU level (always works):** the GPU has running processes, and nobody has a CONFIRMED booking covering *now* → flag it. This alone backs up the resume bullet.
- **Booking tag (when available):** users launch jobs with `GPUSLOT_BOOKING=<bookingId> python train.py`. The agent reads it from `/proc/<pid>/environ`. A process tagged with someone else's booking, or a stale one, gets flagged individually. If `/proc/<pid>` is unreadable or missing, the tag is just `null`.

### 5b. Agent (runs on the GPU server)
```python
# agent.py: stdlib only, pushes every 5 s
import subprocess, json, time, urllib.request, os

def csv(args):
    out = subprocess.check_output(["nvidia-smi", *args, "--format=csv,noheader,nounits"], text=True)
    return [l.split(", ") for l in out.strip().splitlines() if l]

def booking_tag(pid):
    try:
        env = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
        return next((e.split(b"=", 1)[1].decode() for e in env if e.startswith(b"GPUSLOT_BOOKING=")), None)
    except OSError:
        return None          # other namespace or no permission → GPU-level flagging still works

while True:
    gpus = csv(["--query-gpu=index,uuid,utilization.gpu,memory.used,memory.total,temperature.gpu"])
    index_of = {g[1]: g[0] for g in gpus}                       # uuid → index
    procs = csv(["--query-compute-apps=gpu_uuid,pid,used_memory"])
    body = {
        "server": os.uname().nodename,
        "gpus": [dict(zip(["index", "uuid", "util", "memUsed", "memTotal", "temp"], g)) for g in gpus],
        "procs": [{"gpuIndex": index_of.get(p[0]), "pid": p[1], "memUsed": p[2],
                   "bookingTag": booking_tag(p[1])} for p in procs],
    }
    req = urllib.request.Request(os.environ["GPUSLOT_URL"] + "/api/agent/metrics", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-Agent-Token": os.environ["GPUSLOT_TOKEN"]})
    try:
        urllib.request.urlopen(req, timeout=3)
    except Exception as e:
        print("push failed:", e)
    time.sleep(5)
```
The agent talks to the backend over plain REST, because it cannot always hold a socket open. The backend talks to browsers over STOMP. That split matches the resume ("from a server agent … over WebSockets to a React dashboard").

> **Your college server:** the A100 sits behind Jupyter, so the agent may not be able to reach your backend. Point `GPUSLOT_URL` at the deployed backend, which is public HTTPS, or use a `cloudflared` tunnel. As a fallback, add a `--file` mode that appends JSON lines, then `jget` the file and replay it. Record a real 1-hour trace either way; it makes the demo authentic.

### 5c. Broadcasting
```java
@PostMapping("/api/agent/metrics")
void ingest(@RequestBody AgentPayload p) {
    metricsService.save(p);                                    // UsageSample + GpuProcess rows
    p.gpus().forEach(g -> broker.convertAndSend("/topic/gpu/" + g.index(), g));  // SimpMessagingTemplate
}
```

### 5d. Fair-share queue
When a slot frees up (a cancellation or an early finish), rank the waitlist:
```
priority  = hours used in the last 7 days   (lower = served first)
tie-break = requested_at                    (earlier first)
```
One SQL query does it: sum `end_at - start_at` over COMPLETED/CONFIRMED bookings in the last 7 days, `LEFT JOIN` the waitlist, `ORDER BY used, requested_at`.

The top user gets a CONFIRMED booking **created automatically** for `min(wanted_hours, free gap)`, is removed from the waitlist, and gets a STOMP alert. If they don't want it, they cancel, and the slot goes to the next person through the same path. No OFFERED state or expiry timer is needed.

> **Interview point:** this is a simplified version of the fair-share scheduling that HPC schedulers like Slurm use. They also apply decay, so older usage counts less. Mention it as the next upgrade.

### 5e. `@Scheduled` jobs (`QuotaJobs`)
| Job | Every | Does |
|---|---|---|
| `warnEndingSoon` | 1 min | bookings ending in 10 min → STOMP alert to that user |
| `flagUnbooked` | 1 min | GPU with recent processes and no booking covering now → flag + alert admins. Process tagged with a booking that isn't active now → flag + alert the current slot holder. |
| `completeBookings` | 1 min | CONFIRMED and ended → COMPLETED |
| `pruneSamples` | nightly | delete samples older than 24 h |

No auto-kill: the agent would need root, and killing someone's training job by mistake is worse than flagging it. Say this in the README; it shows judgment.

---

## 6. Milestones

| Day | Deliverable |
|---|---|
| 1 | Spring Initializr, `docker-compose.yml`, Flyway schema with exclusion constraint, entities |
| 2 | Booking endpoints, 409/422 handling, weekly quota check, springdoc |
| 3 | Agent + `/api/agent/metrics`, STOMP config, broadcast |
| 4 | Fair-share waitlist + `@Scheduled` jobs |
| 5 | Tests (below) + GitHub Actions; N+1 before/after |
| 6 | React: GPU cards with live charts, booking calendar, my-usage page |
| 7 | Deploy: API on Render or Railway, Postgres on Neon, React on Vercel |
| 8 | Run the agent on the real A100 against the deployed API, record a demo GIF, README with architecture diagram |
| 9 | Buffer / Spring Security (session login, USER vs ADMIN) |

---

## 7. Tests

- `BookingRepositoryTest` (`@DataJpaTest` + Testcontainers Postgres, since H2 has no exclusion constraints): an overlapping booking fails; `[10,12)` then `[12,14)` succeeds; a cancelled booking doesn't block.
- **Concurrency test:** two threads book the same slot → exactly one succeeds.
- `FairShareServiceTest` (Mockito): user with fewer hours ranks first; tie broken by request time; the freed slot is assigned automatically.
- `QuotaJobsTest`: GPU busy with no active booking → flagged; GPU busy during a booking → not flagged; process tagged with another booking → flagged.
- `BookingServiceTest`: over weekly quota → `QuotaExceededException` → 422.

---

## 8. Demo script

1. Two users try to book 14:00–16:00 at the same time → one 201, one 409.
2. Dashboard shows live utilization from the real A100.
3. Start a `python -c "import torch; ..."` job with no booking → the GPU is flagged within a minute.
4. Cancel a booking → the waitlisted user with the least usage gets it automatically and sees an alert.

---

## 9. Interview prep (put short answers in the README)

- **Why an exclusion constraint instead of a check in Java?** Two requests can both pass the Java check at the same moment; only the database sees both writes.
- **What is N+1, and how did you fix it?** Show the before/after query logs (`@EntityGraph`, or `JOIN FETCH`).
- **Optimistic vs pessimistic locking**, and why neither is needed here (the constraint does the job).
- **Why the agent pushes over REST but the dashboard uses WebSockets.**
- **Why flag instead of kill**, and the per-user attribution limits on a shared Jupyter account.
