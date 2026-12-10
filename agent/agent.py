"""GPU Slot agent: pushes nvidia-smi stats to the backend every 5 s. Stdlib only.

  GPUSLOT_URL=https://your-backend GPUSLOT_TOKEN=... python agent.py
  python agent.py --once      # print one payload and exit (no network), to check the parsing
"""
import json, os, subprocess, sys, time, urllib.request


def smi(*args):
    out = subprocess.check_output(["nvidia-smi", *args, "--format=csv,noheader,nounits"], text=True)
    return [[c.strip() for c in line.split(",")] for line in out.strip().splitlines() if line.strip()]


def num(x):
    try:
        return int(float(x))
    except ValueError:
        return 0          # nvidia-smi prints "[N/A]" for some fields


def booking_tag(pid):
    """Jobs started as `GPUSLOT_BOOKING=<id> python train.py` carry their booking id in their environment."""
    try:
        env = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
        return next((e.split(b"=", 1)[1].decode() for e in env if e.startswith(b"GPUSLOT_BOOKING=")), None)
    except OSError:
        return None       # other namespace / no permission: the backend still flags at GPU level


def snapshot():
    gpus = smi("--query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu")
    index_of = {g[1]: num(g[0]) for g in gpus}                     # uuid -> index
    procs = smi("--query-compute-apps=gpu_uuid,pid,used_memory")
    return {
        "server": os.uname().nodename,
        "gpus": [dict(index=num(g[0]), uuid=g[1], name=g[2], util=num(g[3]), memUsed=num(g[4]),
                      memTotal=num(g[5]), temp=num(g[6])) for g in gpus],
        "procs": [dict(gpuIndex=index_of.get(p[0]), pid=num(p[1]), memUsed=num(p[2]),
                       bookingTag=booking_tag(p[1])) for p in procs],
    }


def push(body):
    req = urllib.request.Request(
        os.environ["GPUSLOT_URL"].rstrip("/") + "/api/agent/metrics", json.dumps(body).encode(),
        {"Content-Type": "application/json", "X-Agent-Token": os.environ["GPUSLOT_TOKEN"]})
    urllib.request.urlopen(req, timeout=3)


if __name__ == "__main__":
    if "--once" in sys.argv:
        print(json.dumps(snapshot(), indent=2))
        sys.exit()
    while True:
        try:
            push(snapshot())
        except Exception as e:     # keep going: the backend or network may be briefly down
            print("push failed:", e, file=sys.stderr)
        time.sleep(5)
