# GPU Slot v1 (Spring Boot)

Fair-share GPU booking for a shared lab server. Spring Boot 4 + PostgreSQL, a small Python agent on the GPU box, STOMP over WebSocket for live data.
Build plan: [docs/PLAN.md](../docs/PLAN.md).

## Run
```bash
docker-compose up -d db                  # PostgreSQL 16
cd backend && ./mvnw spring-boot:run     # API on :8080, Flyway creates the schema
./mvnw test                              # needs Docker (Testcontainers)
```
With Colima: `export DOCKER_HOST=unix://$HOME/.colima/default/docker.sock TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock`

Agent (on the GPU server): `GPUSLOT_URL=http://<backend> GPUSLOT_TOKEN=dev-agent-token python agent/agent.py`
(`--once` prints one payload without sending). Start jobs as `GPUSLOT_BOOKING=<bookingId> python train.py` to tag them.

## Frontend (React + Vite)
```bash
cd frontend && npm install && npm run dev     # http://localhost:5173, talks to :8080 (override with VITE_API_URL)
```
- **Dashboard:** live GPU cards (utilization chart filled from recent history, memory, temperature), who has each GPU and until when, a 24-hour availability strip, and "Free right now / your next booking / your week" tiles.
- **Booking panel:** pick GPU, day, start and duration; it shows the slot on that day's timeline, tells you immediately if it clashes or exceeds your quota, and can find the next free slot or join the waitlist.
- **Schedule:** 7-day timeline per GPU (click a day to book). **My bookings:** quota and upcoming bookings with two-step cancel.
- Alerts arrive as toasts. Dark mode, keyboard and screen-reader labels, mobile layout.
No login yet: pick or add a user in the header.

## API
| | |
|---|---|
| `POST /api/users` `{username, weeklyQuotaHours?}` | create user |
| `GET /api/gpus` | GPUs with latest metrics + current booking |
| `GET /api/gpus/{id}/history?minutes=5` | recent samples (fills the charts on page load) |
| `GET /api/bookings?gpuId=&from=&to=&page=&size=` | calendar window (paginated) |
| `POST /api/bookings` `{userId,gpuId,startAt,endAt}` | 201, **409** overlap, **422** over weekly quota, 400 invalid |
| `DELETE /api/bookings/{id}` | cancel, freed time goes to the fair-share waitlist |
| `POST /api/waitlist` `{userId,gpuId,wantedHours}` | join queue |
| `GET /api/users/{id}/usage` | hours this week vs quota |
| `POST /api/agent/metrics` | agent push, header `X-Agent-Token` |
| WS `/ws`, subscribe `/topic/gpu/{gpuId}` | live metrics; `/topic/alerts/{userId}` and `/topic/alerts/admin` for warnings |

## Design notes
- **No double booking:** a PostgreSQL exclusion constraint (`btree_gist`, `tstzrange(start_at, end_at, '[)')`), so concurrent requests cannot both win. Tested with 8 parallel threads.
- **Fair share:** waitlist ranked by GPU hours used in the last 7 days, ties by who asked first; the freed slot is booked for them automatically.
- **Flag, never kill:** `@Scheduled` jobs flag a busy GPU nobody has booked (works even when all jobs share one Linux user) and processes tagged with a different booking.
- **N+1:** `BookingRepository.findInWindow` uses `@EntityGraph`; remove it and enable `spring.jpa.show-sql` to see the extra queries.
- **Known gaps:** no login (callers pass `userId`), quota check and insert are not atomic, no usage decay.
