#!/usr/bin/env bash
# Backup tunnel on a reserved zrok name (create it once: zrok2 enable <token>; zrok2 create name gpuslot).
while true; do
  /workspace/.tunnels/zrok2 share public --headless -n public:gpuslot --backend-mode proxy http://127.0.0.1:8100 >> /workspace/.tunnels/zrok.log 2>&1
  sleep 5
done
