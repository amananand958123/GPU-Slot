#!/bin/bash
# Idempotent: starts the app, its watcher and the zrok backup tunnel if they are not already running.
# Call it from the container's startup script, or by hand after a container restart. Does not touch Cloudflare/ngrok.
D=/workspace/gpu-slot/server
pgrep -f "[b]ash ./run.sh" >/dev/null || (cd $D && setsid nohup ./run.sh >/dev/null 2>&1 </dev/null &)
pgrep -f "[b]ash ./watch.sh" >/dev/null || (cd $D && setsid nohup ./watch.sh >> /var/lib/gpuslot/watch.log 2>&1 </dev/null &)
pgrep -f "[s]tart-zrok.sh" >/dev/null || (cd /workspace/.tunnels && setsid nohup ./start-zrok.sh >/dev/null 2>&1 </dev/null &)
echo "app + watcher + zrok ensured"
