"""GPU Slot client: a Python SDK, a command line and an MCP server in one file. Standard library only.

  export GPUSLOT_URL=https://your-site GPUSLOT_KEY=gs_...
  python gpuslot.py lease | jobs | extend
  python gpuslot.py run "python train.py" [-e K=V] [--wait]     # --wait streams the log and exits with the job's exit code
  python gpuslot.py logs 3 [-f] | kill 3 | put LOCAL REMOTE | get REMOTE LOCAL | archive out.tar.gz
  python gpuslot.py mcp                                          # MCP server on stdio, for Claude Desktop, Claude Code, Cursor...

  from gpuslot import GPUSlot
  s = GPUSlot(); job = s.run("nvidia-smi"); print(s.wait(job)["state"])
"""
import argparse, json, os, sys, time, urllib.error, urllib.parse, urllib.request

DONE = ("RUNNING", "QUEUED")

class Error(Exception):
    """An error answered by the server. `code` is the machine-readable one (invalid_key, lease_ended, frozen, too_many_jobs...)."""
    def __init__(self, status, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code); self.status, self.code = status, code

class GPUSlot:
    def __init__(self, url=None, key=None):
        self.url, self.key = (url or os.environ.get("GPUSLOT_URL", "")).rstrip("/"), key or os.environ.get("GPUSLOT_KEY", "")
        if not (self.url and self.key): raise SystemExit("Set GPUSLOT_URL and GPUSLOT_KEY (or pass them in).")

    def _call(self, method, path, body=None, raw=False):
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + self.key, **({"Content-Type": "application/json"} if data and not isinstance(body, bytes) else {})}
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, data=data, method=method, headers=headers), timeout=120) as r: out = r.read()
        except urllib.error.HTTPError as e:
            try: d = json.loads(e.read() or b"{}").get("detail", {})
            except ValueError: d = {}
            d = d if isinstance(d, dict) else {"error": str(d)}
            raise Error(e.code, d.get("error", e.reason), d.get("detail", "")) from None
        return out if raw else json.loads(out)

    def lease(self): return self._call("GET", "/v1/lease")
    def extend(self): return self._call("POST", "/v1/lease/extend")["result"]
    def events(self, since=0): return self._call("GET", f"/v1/events?since={since}")
    def jobs(self): return self._call("GET", "/v1/jobs")
    def job(self, jid): return self._call("GET", f"/v1/jobs/{jid}")
    def kill(self, jid): return self._call("POST", f"/v1/jobs/{jid}/kill")
    def logs(self, jid, offset=0): return self._call("GET", f"/v1/jobs/{jid}/logs?offset={offset}")
    def put(self, remote, data): return self._call("PUT", "/v1/files/" + urllib.parse.quote(remote), bytes(data))["bytes"]
    def get(self, remote): return self._call("GET", "/v1/files/" + urllib.parse.quote(remote), raw=True)
    def archive(self): return self._call("GET", "/v1/archive", raw=True)

    def run(self, command, env=None):
        """Start a command. Works before your slot starts too: it is queued and starts by itself. Returns the job id."""
        return self._call("POST", "/v1/jobs", {"command": command, **({"env": env} if env else {})})["id"]

    def tail(self, jid, poll=2.0):
        """Yields log text as it arrives; returns when the job is over and everything was read."""
        off = 0
        while True:
            over = self.job(jid)["state"] not in DONE        # check first, then drain, so the last lines are never lost
            r = self.logs(jid, off); off = r["next"]
            if r["text"]: yield r["text"]
            elif over: return
            else: time.sleep(poll)

    def wait(self, jid, poll=2.0, timeout=None):
        end = time.time() + timeout if timeout else None
        while (j := self.job(jid))["state"] in DONE:
            if end and time.time() > end: raise TimeoutError(f"job {jid} still {j['state']}")
            time.sleep(poll)
        return j

# ---------- MCP (JSON-RPC 2.0 over stdio, one message per line) ----------
def _tools(s):
    S = lambda **p: {"type": "object", "properties": {k: {"type": v[0], "description": v[1]} for k, v in p.items()}, "required": [k for k, v in p.items() if not v[1].endswith("(optional)")]}
    return {
        "gpuslot_lease": ("State of your GPU lease and seconds left.", S(), lambda a: s.lease()),
        "gpuslot_run": ("Run a shell command in your workspace on the GPU server. If your slot has not started yet it is queued and starts by itself. Returns the job id.",
                        S(command=("string", "shell command"), env=("object", "environment variables (optional)")), lambda a: {"job": s.run(a["command"], a.get("env"))}),
        "gpuslot_job": ("Status and exit code of a job.", S(job=("integer", "job id")), lambda a: s.job(a["job"])),
        "gpuslot_logs": ("Job output from a byte offset. Pass the returned `next` as offset to read on.", S(job=("integer", "job id"), offset=("integer", "byte offset (optional)")), lambda a: s.logs(a["job"], a.get("offset", 0))),
        "gpuslot_kill": ("Stop a job.", S(job=("integer", "job id")), lambda a: s.kill(a["job"])),
        "gpuslot_write_file": ("Write a text file into your workspace.", S(path=("string", "relative path"), content=("string", "file contents")), lambda a: {"bytes": s.put(a["path"], a["content"].encode())}),
        "gpuslot_read_file": ("Read a text file from your workspace.", S(path=("string", "relative path")), lambda a: s.get(a["path"]).decode("utf-8", "replace")),
        "gpuslot_events": ("Lease events (ending_soon, grace_started, extended, job_finished...). Check this regularly.", S(since=("integer", "last event id seen (optional)")), lambda a: s.events(a.get("since", 0))),
        "gpuslot_extend": ("Ask for more time. Result: granted, pending_admin or max_extensions.", S(), lambda a: s.extend())}

def mcp(s=None, stdin=sys.stdin, stdout=sys.stdout):
    s, tools = s or GPUSlot(), None; tools = _tools(s)
    send = lambda m: (stdout.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n"), stdout.flush())
    for line in stdin:
        if not line.strip(): continue
        m = json.loads(line); i, method, p = m.get("id"), m.get("method"), m.get("params") or {}
        if method == "initialize": send({"id": i, "result": {"protocolVersion": p.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}}, "serverInfo": {"name": "gpuslot", "version": "1.0"}}})
        elif method == "ping": send({"id": i, "result": {}})
        elif method == "tools/list": send({"id": i, "result": {"tools": [{"name": n, "description": d, "inputSchema": sch} for n, (d, sch, _) in tools.items()]}})
        elif method == "tools/call":
            try:
                out = tools[p["name"]][2](p.get("arguments") or {}); text, bad = out if isinstance(out, str) else json.dumps(out, indent=2), False
            except (Error, KeyError, TypeError) as e: text, bad = (str(e) if isinstance(e, Error) else f"bad call: {e!r}"), True
            send({"id": i, "result": {"content": [{"type": "text", "text": text}], "isError": bad}})
        elif i is not None: send({"id": i, "error": {"code": -32601, "message": f"unknown method {method}"}})      # notifications (no id) need no answer

# ---------- CLI ----------
def cli(argv=None):
    p = argparse.ArgumentParser(prog="gpuslot", description="GPU Slot client. Needs GPUSLOT_URL and GPUSLOT_KEY."); sub = p.add_subparsers(dest="cmd", required=True)
    for n in ("lease", "jobs", "extend", "mcp"): sub.add_parser(n)
    r = sub.add_parser("run"); r.add_argument("command"); r.add_argument("-e", "--env", action="append", default=[], metavar="K=V"); r.add_argument("--wait", action="store_true")
    l = sub.add_parser("logs"); l.add_argument("job", type=int); l.add_argument("-f", "--follow", action="store_true")
    sub.add_parser("kill").add_argument("job", type=int)
    u = sub.add_parser("put"); u.add_argument("local"); u.add_argument("remote")
    g = sub.add_parser("get"); g.add_argument("remote"); g.add_argument("local")
    sub.add_parser("archive").add_argument("out")
    a = p.parse_args(argv)
    if a.cmd == "mcp": return mcp()
    s = GPUSlot()
    try:
        if a.cmd in ("lease", "jobs"): print(json.dumps(getattr(s, a.cmd)(), indent=2))
        elif a.cmd == "extend": print(s.extend())
        elif a.cmd == "kill": s.kill(a.job); print("killed", a.job)
        elif a.cmd == "put": print(s.put(a.remote, open(a.local, "rb").read()), "bytes")
        elif a.cmd == "get": open(a.local, "wb").write(s.get(a.remote))
        elif a.cmd == "archive": open(a.out, "wb").write(s.archive())     # ponytail: held in memory; stream to disk if workspaces grow past a few GB
        elif a.cmd == "logs":
            if a.follow: [print(t, end="", flush=True) for t in s.tail(a.job)]
            else: print(s.logs(a.job)["text"], end="")
        elif a.cmd == "run":
            jid = s.run(a.command, dict(e.split("=", 1) for e in a.env) or None)
            if not a.wait: return print(jid)
            [print(t, end="", flush=True) for t in s.tail(jid)]
            j = s.job(jid); return j["exit_code"] if j["exit_code"] is not None else int(j["state"] not in ("SUCCEEDED", "FINISHED"))
    except Error as e: sys.exit(f"error: {e}")

if __name__ == "__main__": sys.exit(cli())
