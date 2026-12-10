#!/bin/bash
# Restart-on-crash wrapper (no systemd/supervisor in the GPU container). Reads secrets from ./.env (mode 600).
cd "$(dirname "$0")"
set -a; . ./.env; set +a
export GS_ISOLATE=1 GS_WORK=/var/lib/gpuslot/work GS_DB=/var/lib/gpuslot/gpuslot.db
export GS_BACKUP_DIR=${GS_BACKUP_DIR:-/workspace/gpu-slot/backups} GS_PUBLIC_URL=${GS_PUBLIC_URL:-https://gpuslot.shares.zrok.io}
mkdir -p /var/lib/gpuslot "$GS_BACKUP_DIR"
while true; do
  venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8100 --proxy-headers --forwarded-allow-ips="127.0.0.1" >> /var/lib/gpuslot/server.log 2>&1
  sleep 3
done
