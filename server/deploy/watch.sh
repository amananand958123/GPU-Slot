#!/bin/bash
# Self-heal + alert for the app. Every 30 s it asks /healthz (which also fails if the lease timer thread has stopped).
# After 3 misses in a row it alerts and restarts ONLY the app; run.sh brings it back in seconds. Running jobs are separate
# process groups and survive. Tunnels are never touched. Alerts go to GS_ADMIN_NTFY (an ntfy.sh topic URL) if you set one in .env.
cd "$(dirname "$0")"; [ -f .env ] && { set -a; . ./.env; set +a; }
URL=${HEALTH_URL:-http://127.0.0.1:8100/healthz}; EVERY=${WATCH_INTERVAL:-30}; PATTERN=${RESTART_PATTERN:-"[u]vicorn app:app"}
alert() { echo "$(date -u +%FT%TZ) $1"; [ -n "$GS_ADMIN_NTFY" ] && curl -s -m 10 -H "Title: GPU Slot" -d "$1" "$GS_ADMIN_NTFY" >/dev/null; }
miss=0
while sleep "$EVERY"; do
  if curl -fsS -m 8 "$URL" >/dev/null 2>&1; then [ $miss -ge 3 ] && alert "GPU Slot is answering again."; miss=0
  else miss=$((miss + 1)); fi
  if [ $miss -ge 3 ] && [ $((miss % 10)) -eq 3 ]; then alert "GPU Slot is not answering; restarting the app."; pkill -f "$PATTERN"; fi
done
