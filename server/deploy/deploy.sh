#!/bin/bash
# Swap in the staged version. Restarts ONLY the app. Rolls itself back if the new version is not healthy.
S=/workspace/gpu-slot/server; ST=/workspace/gpu-slot/staging; TS=$(date +%Y%m%d-%H%M%S); R=$S/rollback/$TS
mkdir -p $R && cp -a $S/app.py $S/static $S/run.sh $S/start.sh $R/ && echo "rollback copy: $R"
restart() { pkill -f "[b]ash ./run.sh"; pkill -f "[u]vicorn app:app"; sleep 1; (cd $S && setsid nohup ./run.sh >/dev/null 2>&1 </dev/null &); }
healthy() { for i in $(seq 1 25); do curl -fsS -m 3 "localhost:8100/$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
cp $ST/app.py $S/app.py && cp $ST/static/index.html $ST/static/app.css $ST/static/app.js $ST/static/AGENTS.md $S/static/ && cp $ST/watch.sh $ST/start.sh $S/ && chmod +x $S/watch.sh $S/start.sh
restart
if healthy healthz; then echo "NEW VERSION HEALTHY"
else
  echo "UNHEALTHY -> ROLLING BACK"; cp $R/app.py $S/app.py; rm -f $S/static/app.css $S/static/app.js; cp $R/static/* $S/static/; restart
  healthy api/status && echo "rolled back, healthy" || echo "ROLLBACK ALSO UNHEALTHY - needs a human"
fi
pgrep -f "[b]ash ./watch.sh" >/dev/null || (cd $S && setsid nohup ./watch.sh >> /var/lib/gpuslot/watch.log 2>&1 </dev/null &)
