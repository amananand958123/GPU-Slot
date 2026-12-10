"""GPU Slot v2: guests request time, the admin approves, the guest's AI agent gets a time-boxed API key and runs jobs.
One process, SQLite, no external services. The lease timer (tick) is the source of truth; nothing trusts a client clock."""
import hashlib, hmac, os, pwd, re, secrets, shutil, signal, sqlite3, subprocess, threading, time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Cookie, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

E = os.environ.get
DB_PATH = E("GS_DB", "gpuslot.db")
WORK = Path(E("GS_WORK", "/tmp/gpuslot-work"))
ADMIN_PASSWORD = E("GS_ADMIN_PASSWORD", "")          # empty = admin login disabled
ISOLATE = E("GS_ISOLATE") == "1"                      # one Linux user per lease (needs root); off for dev/tests
MAX_HOURS, STEP_H = float(E("GS_MAX_HOURS", 8)), float(E("GS_EXT_STEP_HOURS", 1))
MAX_EXT, GRACE, WARN = int(E("GS_MAX_EXT", 2)), int(E("GS_GRACE_SECONDS", 600)), int(E("GS_WARN_SECONDS", 600))
KILL_GRACE, RETAIN = int(E("GS_KILL_GRACE", 30)), int(E("GS_RETAIN_SECONDS", 86400))
MAX_JOBS, MAX_UPLOAD = 4, 50 * 1024 * 1024

OFFSET = [0]                                          # tests move the clock with this
def now() -> int: return int(time.time()) + OFFSET[0]

SCHEMA = """
create table if not exists requests(id integer primary key, name text, email text, purpose text, hours real,
  preferred_start integer, status text, gtoken text unique, deny_reason text, created integer);
create table if not exists leases(id integer primary key, request_id integer, start integer, end integer, state text,
  key_hash text unique, key_reveal text, extensions integer default 0, os_user text, workdir text, grace_until integer,
  ext_pending integer default 0, warned integer default 0, ended_reason text, ended_at integer, cleaned integer default 0);
create table if not exists jobs(id integer primary key, lease_id integer, command text, pid integer, state text,
  exit_code integer, started integer, ended integer);
create table if not exists events(id integer primary key, lease_id integer, ts integer, kind text, msg text);
create table if not exists audit(id integer primary key, ts integer, actor text, action text, detail text);
create table if not exists sessions(token text primary key, expires integer);
"""
LOCK, db = threading.RLock(), None
PROCS: dict[int, subprocess.Popen] = {}               # job id -> child (only for jobs started by this process)

def connect(path=None):
    global db
    db = sqlite3.connect(path or DB_PATH, check_same_thread=False, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("pragma journal_mode=wal"); db.executescript(SCHEMA)
    (WORK / "logs").mkdir(parents=True, exist_ok=True)

def q(sql, *a):
    with LOCK: return [dict(r) for r in db.execute(sql, a)]
def q1(sql, *a):
    r = q(sql, *a); return r[0] if r else None
def ex(sql, *a):
    with LOCK: return db.execute(sql, a).lastrowid
def event(lid, kind, msg=""): ex("insert into events(lease_id,ts,kind,msg) values(?,?,?,?)", lid, now(), kind, msg)
def audit(actor, action, detail=""): ex("insert into audit(ts,actor,action,detail) values(?,?,?,?)", now(), actor, action, detail)
def sha(s): return hashlib.sha256(s.encode()).hexdigest()

# ---------- scheduling ----------
def busy(): return q("select * from leases where state in ('ACTIVE','GRACE')")
def running(lid): return q("select * from jobs where lease_id=? and state='RUNNING'", lid)

def next_start(preferred):
    last = q1("select max(end) m from leases where state in ('QUEUED','ACTIVE','GRACE')")["m"] or 0
    return max(preferred or 0, last, now())

def make_lease(req, hours, start):
    key = "gs_" + secrets.token_urlsafe(24)
    lid = ex("insert into leases(request_id,start,end,state,key_hash,key_reveal) values(?,?,?,?,?,?)",
             req["id"], start, start + int(hours * 3600), "QUEUED", sha(key), key)
    ex("update requests set status='APPROVED' where id=?", req["id"])
    return lid

def activate(L):
    user, wd = f"gs{L['id']}", WORK / f"lease{L['id']}"
    wd.mkdir(parents=True, exist_ok=True)
    if ISOLATE:
        subprocess.run(["useradd", "-M", "-s", "/bin/bash", "-d", str(wd), user], capture_output=True)
        pw = pwd.getpwnam(user); os.chown(wd, pw.pw_uid, pw.pw_gid); os.chmod(wd, 0o700)
    ex("update leases set state='ACTIVE', os_user=?, workdir=? where id=?", user, str(wd), L["id"])
    event(L["id"], "started", "Your slot has started. The API key is now live.")

def grant_extension(L):
    ex("update leases set end=end+?, extensions=extensions+1, state='ACTIVE', warned=0, ext_pending=0, grace_until=null where id=?",
       int(STEP_H * 3600), L["id"])
    event(L["id"], "extended", f"Extended by {STEP_H:g} h.")

def request_extension(L):
    """granted | pending_admin | max_extensions. Someone waiting means the admin decides; otherwise automatic."""
    if L["extensions"] >= MAX_EXT: return "max_extensions"
    if q1("select 1 x from leases where state='QUEUED'"):
        ex("update leases set ext_pending=1 where id=?", L["id"]); event(L["id"], "extension_requested", "Waiting for the admin.")
        return "pending_admin"
    grant_extension(L); return "granted"

# ---------- processes ----------
def _killpg(pid, sig):
    try: os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError): pass

def kill_job(J, why="killed"):
    if J["state"] != "RUNNING": return
    ex("update jobs set state='KILLED', ended=? where id=?", now(), J["id"])
    _killpg(J["pid"], signal.SIGTERM)
    t = threading.Timer(KILL_GRACE, _killpg, (J["pid"], signal.SIGKILL)); t.daemon = True; t.start()

def end_lease(L, reason):
    for J in running(L["id"]): kill_job(J)
    ex("update leases set state='ENDED', ended_reason=?, ended_at=?, ext_pending=0 where id=?", reason, now(), L["id"])
    event(L["id"], "ended", {"completed": "Your slot ended.", "left": "You chose to leave; jobs were stopped.",
          "no_answer": "No answer, so running jobs were stopped.", "admin": "The admin ended this slot.",
          "extension_denied": "Extension was not approved; jobs were stopped."}.get(reason, reason))
    if ISOLATE and L["os_user"]:                       # nothing owned by the lease user may survive
        threading.Timer(KILL_GRACE + 1, lambda: subprocess.run(["pkill", "-KILL", "-u", L["os_user"]], capture_output=True)).start()

def reap():
    for jid, p in list(PROCS.items()):
        rc = p.poll()
        if rc is not None:
            del PROCS[jid]
            ex("update jobs set state=?, exit_code=?, ended=? where id=? and state='RUNNING'", "SUCCEEDED" if rc == 0 else "FAILED", rc, now(), jid)
    for J in q("select * from jobs where state='RUNNING'"):   # started before a restart: no handle, only liveness
        if J["id"] not in PROCS:
            try: os.kill(J["pid"], 0)
            except ProcessLookupError: ex("update jobs set state='FAILED', ended=? where id=?", now(), J["id"])
            except PermissionError: pass

def tick():
    with LOCK:
        reap(); t = now()
        for L in busy():
            if L["state"] == "ACTIVE":
                if not L["warned"] and t >= L["end"] - WARN:
                    ex("update leases set warned=1 where id=?", L["id"]); event(L["id"], "ending_soon", f"Ends in about {WARN // 60} minutes.")
                if t >= L["end"]:
                    if running(L["id"]):
                        ex("update leases set state='GRACE', grace_until=? where id=?", t + GRACE, L["id"])
                        event(L["id"], "grace_started", f"Time is up but a job is running. Extend or leave within {GRACE // 60} minutes.")
                    else: end_lease(L, "completed")
            elif not running(L["id"]): end_lease(L, "completed")
            elif t >= L["grace_until"]: end_lease(L, "no_answer")      # silence never keeps the GPU
        if not busy():
            nxt = q1("select * from leases where state='QUEUED' and start<=? order by start,id limit 1", t)
            if nxt: activate(nxt)
        if RETAIN:                                                       # outputs stay downloadable for a day
            for L in q("select * from leases where state in ('ENDED','REVOKED') and cleaned=0 and ended_at<?", t - RETAIN):
                shutil.rmtree(L["workdir"] or "/nonexistent", ignore_errors=True)
                if ISOLATE and L["os_user"]: subprocess.run(["userdel", L["os_user"]], capture_output=True)
                ex("update leases set cleaned=1 where id=?", L["id"])

def start_job(L, command, env):
    if len(running(L["id"])) >= MAX_JOBS: raise api_err(429, "too_many_jobs", f"At most {MAX_JOBS} jobs at once.")
    jid = ex("insert into jobs(lease_id,command,state,started) values(?,?,?,?)", L["id"], command, "RUNNING", now())
    log = open(WORK / "logs" / f"job-{jid}.log", "wb")
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": L["workdir"], "USER": L["os_user"] or "", "TERM": "dumb", **(env or {}),
         "GPUSLOT_LEASE_END": str(L["end"])}
    cmd = ["bash", "-lc", command]
    if ISOLATE:
        pw = pwd.getpwnam(L["os_user"])
        cmd = ["setpriv", "--reuid", str(pw.pw_uid), "--regid", str(pw.pw_gid), "--clear-groups", "--"] + cmd
    p = subprocess.Popen(cmd, cwd=L["workdir"], env=e, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    PROCS[jid] = p; ex("update jobs set pid=? where id=?", p.pid, jid)
    return jid

# ---------- helpers ----------
def api_err(status, code, detail=""): return HTTPException(status, {"error": code, "detail": detail})

def pub(L):
    if not L: return None
    d = {k: L[k] for k in ("id", "start", "end", "state", "extensions", "grace_until", "ext_pending", "ended_reason")}
    d["seconds_left"] = max(0, L["end"] - now()) if L["state"] in ("ACTIVE", "GRACE") else None
    return d

def short_name(n):
    p = n.split(); return p[0] + (f" {p[-1][0]}." if len(p) > 1 else "")

_gpu = [0, None]
def gpu_info():
    if now() - _gpu[0] < 3: return _gpu[1]
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout.splitlines()[0]
        n, u, mu, mt, tp = [x.strip() for x in o.split(",")]
        _gpu[:] = [now(), dict(name=n, util=int(u), mem_used=int(mu), mem_total=int(mt), temp=int(tp))]
    except Exception: _gpu[:] = [now(), None]
    return _gpu[1]

def safe_path(L, rel):
    root = Path(L["workdir"]).resolve(); p = (root / rel).resolve()
    if p != root and root not in p.parents: raise api_err(400, "bad_path", "Path escapes the lease workspace.")
    return p

# ---------- app ----------
@asynccontextmanager
async def lifespan(app):
    connect()
    stop = threading.Event()
    def loop():
        while not stop.wait(2):
            try: tick()
            except Exception as e: print("tick error:", e, flush=True)
    if E("GS_TICK", "1") == "1": threading.Thread(target=loop, daemon=True).start()
    yield
    stop.set()

app = FastAPI(title="GPU Slot", lifespan=lifespan)

# --- public / guest ---
class NewRequest(BaseModel):
    name: str; email: str; purpose: str; hours: float; preferred_start: Optional[int] = None

@app.get("/api/status")
def status():
    cur = q1("select l.*, r.name from leases l join requests r on r.id=l.request_id where l.state in ('ACTIVE','GRACE')")
    queue = q("select l.start, l.end, r.name from leases l join requests r on r.id=l.request_id where l.state='QUEUED' order by l.start")
    return {"now": now(), "gpu": gpu_info(), "max_hours": MAX_HOURS,
            "current": cur and {"who": short_name(cur["name"]), "ends": cur["end"], "state": cur["state"]},
            "queue": [{"who": short_name(x["name"]), "start": x["start"], "end": x["end"]} for x in queue]}

@app.post("/api/requests", status_code=201)
def new_request(r: NewRequest):
    name, email, purpose = r.name.strip(), r.email.strip().lower(), r.purpose.strip()
    if not (1 <= len(name) <= 80 and 3 <= len(purpose) <= 500): raise api_err(400, "invalid", "Name and purpose are required.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): raise api_err(400, "invalid", "Enter a valid email.")
    if not 0.25 <= r.hours <= MAX_HOURS: raise api_err(400, "invalid", f"Hours must be between 0.25 and {MAX_HOURS:g}.")
    if q1("select count(*) c from requests where email=? and status='PENDING'", email)["c"] >= 3:
        raise api_err(429, "too_many_pending", "You already have pending requests.")
    g = secrets.token_urlsafe(16)
    ex("insert into requests(name,email,purpose,hours,preferred_start,status,gtoken,created) values(?,?,?,?,?,?,?,?)",
       name, email, purpose, r.hours, r.preferred_start, "PENDING", g, now())
    return {"gtoken": g}

def guest_req(g):
    r = q1("select * from requests where gtoken=?", g)
    if not r: raise api_err(404, "not_found", "Unknown request link.")
    return r, q1("select * from leases where request_id=?", r["id"])

@app.get("/api/guest/{g}")
def guest_view(g: str):
    r, L = guest_req(g)
    out = {"now": now(), "request": {k: r[k] for k in ("name", "purpose", "hours", "status", "deny_reason")}, "lease": pub(L),
           "key_ready": bool(L and L["key_reveal"]), "jobs": [], "events": []}
    if L:
        out["jobs"] = q("select id,command,state,exit_code,started,ended from jobs where lease_id=? order by id desc limit 20", L["id"])
        out["events"] = q("select ts,kind,msg from events where lease_id=? order by id desc limit 20", L["id"])
        if L["state"] == "QUEUED": out["position"] = q1("select count(*) c from leases where state='QUEUED' and (start,id)<(?,?)", L["start"], L["id"])["c"] + 1
    return out

@app.post("/api/guest/{g}/reveal-key")
def reveal_key(g: str):
    _, L = guest_req(g)
    if not L or not L["key_reveal"]: raise api_err(404, "no_key", "The key was already shown. Ask the admin to reissue.")
    k = L["key_reveal"]; ex("update leases set key_reveal=null where id=?", L["id"]); return {"key": k}

class Answer(BaseModel): answer: str
@app.post("/api/guest/{g}/answer")
def guest_answer(g: str, a: Answer):
    with LOCK:
        _, L = guest_req(g)
        if not L or L["state"] not in ("ACTIVE", "GRACE"): raise api_err(409, "not_active", "No active slot.")
        if a.answer == "leave": end_lease(L, "left"); tick(); return {"result": "left"}
        if a.answer == "extend": return {"result": request_extension(L)}
        raise api_err(400, "invalid", "Answer must be extend or leave.")

@app.post("/api/guest/{g}/end")
def guest_end(g: str):
    return guest_answer(g, Answer(answer="leave"))

@app.post("/api/guest/{g}/cancel")
def guest_cancel(g: str):
    with LOCK:
        r, L = guest_req(g)
        if r["status"] == "PENDING": ex("update requests set status='CANCELLED' where id=?", r["id"])
        elif L and L["state"] == "QUEUED": ex("update leases set state='REVOKED', ended_reason='cancelled', ended_at=? where id=?", now(), L["id"])
        else: raise api_err(409, "cannot_cancel", "Nothing to cancel.")
        return {"ok": True}

@app.get("/api/guest/{g}/jobs/{jid}/log")
def guest_log(g: str, jid: int, offset: int = 0):
    _, L = guest_req(g)
    if not L or not q1("select 1 x from jobs where id=? and lease_id=?", jid, L["id"]): raise api_err(404, "not_found")
    return read_log(jid, offset)

def read_log(jid, offset):
    f = WORK / "logs" / f"job-{jid}.log"
    if not f.exists(): return {"text": "", "next": offset}
    with open(f, "rb") as fh:
        fh.seek(max(0, offset)); b = fh.read(65536)
    return {"text": b.decode("utf-8", "replace"), "next": offset + len(b)}

# --- admin ---
FAILS: dict[str, list[int]] = {}
class Login(BaseModel): password: str

@app.post("/api/admin/login")
def admin_login(l: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now() - t < 300]
    if len(FAILS[ip]) >= 5: raise api_err(429, "too_many_attempts", "Try again in a few minutes.")
    if not ADMIN_PASSWORD or not hmac.compare_digest(l.password.encode(), ADMIN_PASSWORD.encode()):
        FAILS[ip].append(now()); raise api_err(401, "bad_password", "Wrong password.")
    tok = secrets.token_urlsafe(32); ex("insert into sessions values(?,?)", tok, now() + 12 * 3600)
    response.set_cookie("gs_admin", tok, httponly=True, samesite="strict", max_age=12 * 3600, secure=request.headers.get("x-forwarded-proto") == "https")
    audit("admin", "login"); return {"ok": True}

def admin(gs_admin: Optional[str] = Cookie(None)):
    if not gs_admin or not q1("select 1 x from sessions where token=? and expires>?", gs_admin, now()): raise api_err(401, "admin_required", "Admin login required.")

@app.post("/api/admin/logout")
def admin_logout(response: Response, gs_admin: Optional[str] = Cookie(None)):
    if gs_admin: ex("delete from sessions where token=?", gs_admin)
    response.delete_cookie("gs_admin"); return {"ok": True}

@app.get("/api/admin/board")
def board(gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    return {"now": now(), "gpu": gpu_info(),
            "pending": q("select id,name,email,purpose,hours,preferred_start,created from requests where status='PENDING' order by id"),
            "leases": [dict(pub(L), name=L["name"], purpose=L["purpose"]) for L in q(
                """select l.*, r.name, r.purpose from leases l join requests r on r.id=l.request_id
                   where l.state in ('QUEUED','ACTIVE','GRACE') or l.ended_at>? order by l.start desc limit 30""", now() - 86400)],
            "jobs": q("select j.id,j.lease_id,j.command,j.started from jobs j where j.state='RUNNING'"),
            "audit": q("select ts,actor,action,detail from audit order by id desc limit 40")}

class Approve(BaseModel): hours: Optional[float] = None; start: Optional[int] = None
@app.post("/api/admin/requests/{rid}/approve")
def approve(rid: int, a: Approve, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        r = q1("select * from requests where id=? and status='PENDING'", rid)
        if not r: raise api_err(404, "not_found", "No such pending request.")
        hours = a.hours or r["hours"]
        if not 0.25 <= hours <= MAX_HOURS: raise api_err(400, "invalid", f"Hours must be between 0.25 and {MAX_HOURS:g}.")
        lid = make_lease(r, hours, next_start(a.start or r["preferred_start"]))
        audit("admin", "approve", f"{r['name']} {hours:g}h lease {lid}"); tick(); return {"lease": lid}

class Deny(BaseModel): reason: str = ""
@app.post("/api/admin/requests/{rid}/deny")
def deny(rid: int, d: Deny, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    if not q1("select 1 x from requests where id=? and status='PENDING'", rid): raise api_err(404, "not_found")
    ex("update requests set status='DENIED', deny_reason=? where id=?", d.reason[:300], rid); audit("admin", "deny", str(rid)); return {"ok": True}

@app.post("/api/admin/leases/{lid}/end")
def admin_end(lid: int, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        L = q1("select * from leases where id=?", lid)
        if not L or L["state"] not in ("QUEUED", "ACTIVE", "GRACE"): raise api_err(404, "not_found")
        if L["state"] == "QUEUED": ex("update leases set state='REVOKED', ended_reason='admin', ended_at=? where id=?", now(), lid)
        else: end_lease(L, "admin")
        audit("admin", "end_lease", str(lid)); tick(); return {"ok": True}

class Decision(BaseModel): approve: bool
@app.post("/api/admin/leases/{lid}/extension")
def admin_extension(lid: int, d: Decision, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        L = q1("select * from leases where id=? and ext_pending=1", lid)
        if not L: raise api_err(404, "not_found", "No extension is waiting.")
        if d.approve: grant_extension(L)
        elif L["state"] == "GRACE": end_lease(L, "extension_denied"); tick()
        else: ex("update leases set ext_pending=0 where id=?", lid); event(lid, "extension_denied", "The admin declined the extension.")
        audit("admin", "extension_" + ("approved" if d.approve else "denied"), str(lid)); return {"ok": True}

@app.post("/api/admin/jobs/{jid}/kill")
def admin_kill(jid: int, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    J = q1("select * from jobs where id=?", jid)
    if not J: raise api_err(404, "not_found")
    kill_job(J); audit("admin", "kill_job", str(jid)); return {"ok": True}

# --- agent API (Bearer key) ---
def lease_for(authorization, allow_ended=False):
    if not authorization or not authorization.lower().startswith("bearer "): raise api_err(401, "missing_key", "Send Authorization: Bearer <key>.")
    L = q1("select * from leases where key_hash=?", sha(authorization[7:].strip()))
    if not L: raise api_err(401, "invalid_key", "Unknown API key.")
    if L["state"] == "QUEUED": raise api_err(403, "lease_not_active", f"Your slot starts at {L['start']} (unix).")
    if L["state"] in ("ENDED", "REVOKED") and not allow_ended: raise api_err(403, "lease_ended", "Your slot has ended.")
    return L

@app.get("/v1/lease")
def v1_lease(authorization: Optional[str] = Header(None)): return pub(lease_for(authorization, True))

class NewJob(BaseModel): command: str; env: Optional[dict[str, str]] = None
@app.post("/v1/jobs", status_code=201)
def v1_submit(j: NewJob, authorization: Optional[str] = Header(None)):
    with LOCK:
        L = lease_for(authorization)
        if L["state"] != "ACTIVE": raise api_err(403, "lease_in_grace", "Time is up; no new jobs. Extend or finish.")
        if not 1 <= len(j.command) <= 10000: raise api_err(400, "invalid", "Command required.")
        return {"id": start_job(L, j.command, j.env)}

@app.get("/v1/jobs")
def v1_jobs(authorization: Optional[str] = Header(None)):
    return q("select id,command,state,exit_code,started,ended from jobs where lease_id=? order by id desc", lease_for(authorization, True)["id"])

def own_job(L, jid):
    J = q1("select * from jobs where id=? and lease_id=?", jid, L["id"])
    if not J: raise api_err(404, "not_found", "No such job in your lease.")
    return J

@app.get("/v1/jobs/{jid}")
def v1_job(jid: int, authorization: Optional[str] = Header(None)): return own_job(lease_for(authorization, True), jid)

@app.get("/v1/jobs/{jid}/logs")
def v1_logs(jid: int, offset: int = 0, authorization: Optional[str] = Header(None)):
    own_job(lease_for(authorization, True), jid); return read_log(jid, offset)

@app.post("/v1/jobs/{jid}/kill")
def v1_kill(jid: int, authorization: Optional[str] = Header(None)):
    kill_job(own_job(lease_for(authorization), jid)); return {"ok": True}

@app.post("/v1/lease/extend")
def v1_extend(authorization: Optional[str] = Header(None)):
    with LOCK: return {"result": request_extension(lease_for(authorization))}

@app.get("/v1/events")
def v1_events(since: int = 0, authorization: Optional[str] = Header(None)):
    return q("select id,ts,kind,msg from events where lease_id=? and id>? order by id", lease_for(authorization, True)["id"], since)

@app.put("/v1/files/{path:path}")
async def v1_put(path: str, request: Request, authorization: Optional[str] = Header(None)):
    L = lease_for(authorization); p = safe_path(L, path)
    body = await request.body()
    if len(body) > MAX_UPLOAD: raise api_err(413, "too_large", "Max 50 MB per file.")
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(body)
    if ISOLATE: pw = pwd.getpwnam(L["os_user"]); os.chown(p, pw.pw_uid, pw.pw_gid)
    return {"bytes": len(body)}

@app.get("/v1/files/{path:path}")
def v1_get(path: str, authorization: Optional[str] = Header(None)):
    p = safe_path(lease_for(authorization, True), path)
    if not p.is_file(): raise api_err(404, "not_found", "No such file.")
    return FileResponse(p)

STATIC = Path(__file__).parent / "static"
@app.get("/AGENTS.md")
def agents_md(): return FileResponse(STATIC / "AGENTS.md", media_type="text/markdown")
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
