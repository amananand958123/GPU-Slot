# GPU Slot

Share one GPU server fairly. Two generations live here:

| | What | Stack |
|---|---|---|
| **[server/](server/) (v2, deployed)** | Hosted access broker: guests request time, admin approves, AI agents get time-boxed API keys, server-enforced lease timer with an extend-or-leave hand-off, per-lease Linux users, resource caps | Python, FastAPI, SQLite, static web UI |
| **[v1-spring/](v1-spring/) (v1)** | Fair-share booking system with a PostgreSQL exclusion constraint against double booking, waitlist ranked by past usage, live `nvidia-smi` metrics over STOMP/WebSocket | Spring Boot 4, Hibernate, PostgreSQL, React |

A zero-dependency client ([sdk/gpuslot.py](sdk/gpuslot.py)) gives agents a Python SDK, a CLI and an MCP server. Why two versions: v1 was the booking design (database-enforced correctness, fair share). v2 had to run *on* the GPU box with no Java, Postgres or Node available, and add what a real guest needs: API keys for agents, enforced time limits, isolation. See [docs/PRD-v2.md](docs/PRD-v2.md) and [docs/PLAN.md](docs/PLAN.md).
