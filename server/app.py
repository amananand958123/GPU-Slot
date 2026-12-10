"""GPU Slot v2: guests request time, the admin approves, the guest's AI agent gets a time-boxed API key and runs jobs.
One process, SQLite, no external services. The lease timer (tick) is the source of truth; nothing trusts a client clock."""
import asyncio, base64, hashlib, hmac, ipaddress, json, os, pwd, re, secrets, shutil, signal, smtplib, sqlite3, struct, subprocess, sys, threading, time, urllib.request
from collections import defaultdict
from contextlib import asynccontextmanager
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from fastapi import Cookie, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders

E = os.environ.get
DB_PATH = E("GS_DB", "gpuslot.db")
WORK = Path(E("GS_WORK", "/tmp/gpuslot-work"))
BACKUP_DIR = E("GS_BACKUP_DIR", "")                   # hourly copies; restored on boot if the DB is missing
ADMIN_PASSWORD, ADMIN_PASSWORD_HASH, ADMIN_TOTP = E("GS_ADMIN_PASSWORD", ""), E("GS_ADMIN_PASSWORD_HASH", ""), E("GS_ADMIN_TOTP", "")
ISOLATE = E("GS_ISOLATE") == "1"                      # one Linux user per lease (needs root); off for dev/tests
USER_PREFIX = E("GS_USER_PREFIX", "gs")               # lease users are gs1, gs2...; tests use another prefix so they never touch live users
PUBLIC_URL, ADMIN_EMAIL = E("GS_PUBLIC_URL", "http://localhost:8100").rstrip("/"), E("GS_ADMIN_EMAIL", "")
SMTP = dict(host=E("GS_SMTP_HOST", ""), port=int(E("GS_SMTP_PORT", 587)), user=E("GS_SMTP_USER", ""), pw=E("GS_SMTP_PASSWORD", ""), sender=E("GS_SMTP_FROM", ""))
KILL_GRACE, RETAIN = int(E("GS_KILL_GRACE", 30)), int(E("GS_RETAIN_SECONDS", 86400))
MAX_JOBS, MAX_UPLOAD = 4, int(E("GS_MAX_UPLOAD", 50 * 1024 * 1024))
# Per-lease guards. No cgroups in this container, so these are rlimits plus a watchdog that kills offending jobs.
MAX_PROCS, MAX_FILE_GB = int(E("GS_MAX_PROCS", 2048)), float(E("GS_MAX_FILE_GB", 100))
MAX_DISK_GB, MAX_RAM_GB, MAX_LOG_MB = float(E("GS_MAX_DISK_GB", 200)), float(E("GS_MAX_RAM_GB", 300)), float(E("GS_MAX_LOG_MB", 256))
WD_INTERVAL, DISK_INTERVAL = float(E("GS_WD_INTERVAL", 10)), float(E("GS_DISK_INTERVAL", 60))
PUSH_URL, METRICS_TOKEN, KEY_RATE = E("GS_ADMIN_NTFY", ""), E("GS_METRICS_TOKEN", ""), int(E("GS_KEY_RATE", 600))   # ntfy-style push URL; /metrics bearer token; API calls per minute per key
MAX_QUEUED_JOBS = 20
MINER_PORTS = {3333, 4444, 5555, 7777, 14433, 14444, 45560, 45700}      # common mining-pool ports (only flagged for public destinations)
MINERS = ("xmrig", "ethminer", "nbminer", "t-rex", "trex", "phoenixminer", "lolminer", "cpuminer", "minerd", "nanominer", "gminer", "teamredminer", "bzminer")

# Settings the admin can change at runtime (stored in the DB; env gives the defaults).
DEFAULTS = dict(max_hours=float(E("GS_MAX_HOURS", 8)), min_hours=float(E("GS_MIN_HOURS", 0.25)), ext_step_hours=float(E("GS_EXT_STEP_HOURS", 1)),
                max_ext=int(E("GS_MAX_EXT", 2)), grace_seconds=int(E("GS_GRACE_SECONDS", 600)), warn_seconds=int(E("GS_WARN_SECONDS", 600)),
                claim_minutes=int(E("GS_CLAIM_MINUTES", 60)), max_pending=int(E("GS_MAX_PENDING", 40)), frozen=0)
LIMITS = dict(max_hours=(0.25, 48), min_hours=(0.001, 2), ext_step_hours=(0.25, 8), max_ext=(0, 10), grace_seconds=(30, 3600),
              warn_seconds=(30, 3600), claim_minutes=(5, 1440), max_pending=(1, 500), frozen=(0, 1))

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
create table if not exists settings(k text primary key, v text);
create table if not exists blocked(email text primary key, created integer);
"""
def add_col(table, col, ddl):
    if col in [r["name"] for r in q(f"pragma table_info({table})")]: return False
    ex(f"alter table {table} add column {col} {ddl}"); return True

def _m1():    # columns that earlier releases added in place; safe to run on a database that already has them
    if add_col("leases", "claimed", "integer default 0"): ex("update leases set claimed=1")    # leases that predate claiming count as claimed
    add_col("leases", "approved_at", "integer"); add_col("leases", "seen_at", "integer"); add_col("jobs", "kill_at", "integer")

def _m2():    # queued jobs, acceptable-use stamp, tamper-evident audit log, outbound-connection log
    add_col("jobs", "env", "text"); add_col("requests", "aup_at", "integer"); add_col("audit", "hash", "text")
    with LOCK: db.executescript("create table if not exists conns(lease_id integer, ip text, port integer, first integer, last integer, flagged integer default 0, primary key(lease_id, ip, port));")

MIGRATIONS = [_m1, _m2]       # append-only. PRAGMA user_version records how many have run, so each runs once per database.
LOCK, db = threading.RLock(), None
PROCS: dict[int, subprocess.Popen] = {}               # job id -> child (only for jobs started by this process)

def connect(path=None):
    global db
    path = path or DB_PATH
    if BACKUP_DIR and not Path(path).exists():           # fresh container: recover the latest hourly backup
        snaps = sorted(Path(BACKUP_DIR).glob("gpuslot-*.db"))
        if snaps: shutil.copy(snaps[-1], path); print("restored database from", snaps[-1], flush=True)
    db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("pragma journal_mode=wal"); db.executescript(SCHEMA)
    v = db.execute("pragma user_version").fetchone()[0]
    for i, m in enumerate(MIGRATIONS[v:], v + 1): m(); db.execute(f"pragma user_version={i}")
    (WORK / "logs").mkdir(parents=True, exist_ok=True)

def q(sql, *a):
    with LOCK: return [dict(r) for r in db.execute(sql, a)]
def q1(sql, *a):
    r = q(sql, *a); return r[0] if r else None
def ex(sql, *a):
    with LOCK: return db.execute(sql, a).lastrowid
def S(name):
    r = q1("select v from settings where k=?", name)
    return type(DEFAULTS[name])(float(r["v"])) if r else DEFAULTS[name]

def _send(to, subject, body):
    try:
        m = EmailMessage(); m["To"], m["From"], m["Subject"] = to, SMTP["sender"] or SMTP["user"], subject; m.set_content(body)
        with smtplib.SMTP(SMTP["host"], SMTP["port"], timeout=15) as c:
            c.starttls()
            if SMTP["user"]: c.login(SMTP["user"], SMTP["pw"])
            c.send_message(m)
    except Exception as e: print("mail failed:", e, flush=True)

def send_mail(to, subject, body):
    """Inert until GS_SMTP_HOST is set. Sent on a thread so a slow mail server never stalls the lease timer."""
    if SMTP["host"] and to: threading.Thread(target=_send, args=(to, subject, body), daemon=True).start()
NOTIFY = send_mail                                      # tests swap this out

def _push(title, body):
    try: urllib.request.urlopen(urllib.request.Request(PUSH_URL, data=body.encode(), headers={"Title": title.encode("ascii", "ignore").decode()}), timeout=10).close()
    except Exception as e: print("push failed:", e, flush=True)
PUSH = lambda title, body: threading.Thread(target=_push, args=(title, body), daemon=True).start()     # tests swap this out

def tell_admin(title, body):
    """Email and/or a phone push (GS_ADMIN_NTFY = an ntfy.sh topic URL). Both are optional and inert until configured."""
    if ADMIN_EMAIL: NOTIFY(ADMIN_EMAIL, title, body)
    if PUSH_URL: PUSH(title, body)

NOTIFY_KINDS = {"started", "ending_soon", "grace_started", "ended", "extended", "unclaimed"}
def event(lid, kind, msg=""):
    ex("insert into events(lease_id,ts,kind,msg) values(?,?,?,?)", lid, now(), kind, msg)
    if kind in NOTIFY_KINDS:
        r = q1("select r.email, r.name, r.gtoken from leases l join requests r on r.id=l.request_id where l.id=?", lid)
        if r: NOTIFY(r["email"], "GPU Slot: " + msg, f"Hi {r['name']},\n\n{msg}\n\nYour page: {PUBLIC_URL}/#/g/{r['gtoken']}\n")
    if kind == "extension_requested": tell_admin("GPU Slot: extension waiting", f"Lease {lid} asked for more time. {PUBLIC_URL}/#/admin")
def audit(actor, action, detail=""):
    """Each row stores a hash of itself and the previous row, so editing or deleting a middle row is detectable (verify_audit).
    ponytail: someone with write access to the whole database can recompute the chain; keep the head hash off-box if that matters."""
    with LOCK:
        prev = (q1("select hash from audit where hash is not null order by id desc limit 1") or {}).get("hash", ""); t = now()
        ex("insert into audit(ts,actor,action,detail,hash) values(?,?,?,?,?)", t, actor, action, detail, sha(f"{prev}|{t}|{actor}|{action}|{detail}"))

def verify_audit():
    """id of the first row that does not match its hash chain, or None if the log is intact."""
    prev = ""
    for r in q("select id,ts,actor,action,detail,hash from audit where hash is not null order by id"):
        if r["hash"] != sha(f"{prev}|{r['ts']}|{r['actor']}|{r['action']}|{r['detail']}"): return r["id"]
        prev = r["hash"]
def sha(s): return hashlib.sha256(s.encode()).hexdigest()

# ---------- scheduling ----------
def busy(): return q("select * from leases where state in ('ACTIVE','GRACE')")
def running(lid): return q("select * from jobs where lease_id=? and state='RUNNING'", lid)

def schedule():
    """Estimated (start, end) of each queued lease: after the current holder and whoever is queued ahead of it.
    A stored start is only "not before"; showing it raw would put two guests in the same hour. Unclaimed slots do not push anyone back."""
    t, est = max([now()] + [x["end"] for x in busy()]), {}
    for x in q("select id,start,end,claimed from leases where state='QUEUED' order by start,id"):
        s = max(t, x["start"]); est[x["id"]] = (s, s + x["end"] - x["start"])
        if x["claimed"]: t = est[x["id"]][1]
    return est

def next_start(preferred, hours):
    """Earliest time at or after `preferred` where `hours` fits between existing leases (fills gaps, not just the tail)."""
    dur, t = int(hours * 3600), max(preferred or 0, now())
    # Approved-but-unclaimed slots reserve nothing: a guest who has not shown up must not make a present one wait.
    for L in q("select start,end from leases where state in ('ACTIVE','GRACE') or (state='QUEUED' and claimed=1) order by start"):
        if t + dur <= L["start"]: break
        t = max(t, L["end"])
    return t

def make_lease(req, hours, start):
    key = "gs_" + secrets.token_urlsafe(24)
    lid = ex("insert into leases(request_id,start,end,state,key_hash,key_reveal,approved_at) values(?,?,?,?,?,?,?)",
             req["id"], start, start + int(hours * 3600), "QUEUED", sha(key), key, now())
    ex("update requests set status='APPROVED' where id=?", req["id"])
    return lid

def activate(L):
    user, wd = f"{USER_PREFIX}{L['id']}", WORK / f"lease{L['id']}"
    wd.mkdir(parents=True, exist_ok=True)
    if ISOLATE:
        subprocess.run(["useradd", "-M", "-s", "/bin/bash", "-d", str(wd), user], capture_output=True)
        pw = pwd.getpwnam(user); os.chown(wd, pw.pw_uid, pw.pw_gid); os.chmod(wd, 0o700)
    t = now(); shift = max(0, t - L["start"])            # waiting for the GPU must not eat the guest's time
    ex("update leases set state='ACTIVE', os_user=?, workdir=?, start=start+?, end=end+? where id=?", user, str(wd), shift, shift, L["id"])
    event(L["id"], "started", "Your slot has started. The API key is now live.")

def grant_extension(L):
    ex("update leases set end=end+?, extensions=extensions+1, state='ACTIVE', warned=0, ext_pending=0, grace_until=null where id=?",
       int(S("ext_step_hours") * 3600), L["id"])
    event(L["id"], "extended", f"Extended by {S('ext_step_hours'):g} h.")

def request_extension(L):
    """granted | pending_admin | max_extensions. Someone waiting means the admin decides; otherwise automatic."""
    if L["extensions"] >= S("max_ext"): return "max_extensions"
    if q1("select 1 x from leases where state='QUEUED'"):
        ex("update leases set ext_pending=1 where id=?", L["id"]); event(L["id"], "extension_requested", "Waiting for the admin.")
        return "pending_admin"
    grant_extension(L); return "granted"

# ---------- processes ----------
def _killpg(pid, sig):
    try: os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError): pass

def kill_job(J, why="killed"):
    """SIGTERM now; the DB remembers when to escalate to SIGKILL, so a server restart cannot let a stubborn job survive."""
    if J["state"] == "QUEUED": ex("update jobs set state='CANCELLED', ended=? where id=?", now(), J["id"]); return
    if J["state"] != "RUNNING": return
    ex("update jobs set state='KILLED', ended=?, kill_at=? where id=?", now(), now() + KILL_GRACE, J["id"])
    _killpg(J["pid"], signal.SIGTERM)

def end_lease(L, reason):
    for J in running(L["id"]): kill_job(J)
    ex("update leases set state='ENDED', ended_reason=?, ended_at=?, ext_pending=0 where id=?", reason, now(), L["id"])
    event(L["id"], "ended", {"completed": "Your slot ended.", "left": "You chose to leave; jobs were stopped.",
          "no_answer": "No answer, so running jobs were stopped.", "admin": "The admin ended this slot.",
          "extension_denied": "Extension was not approved; jobs were stopped."}.get(reason, reason))

def alive(pid):
    try: os.kill(pid, 0)
    except ProcessLookupError: return False
    except PermissionError: return True
    try: return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"    # a zombie is finished
    except OSError: return True

def finish(J, rc):
    """A job ended by itself. rc None means we lost the exit code (see reap), which is reported as FINISHED rather than guessed."""
    st = "FINISHED" if rc is None else "SUCCEEDED" if rc == 0 else "FAILED"
    ex("update jobs set state=?, exit_code=?, ended=? where id=? and state='RUNNING'", st, rc, now(), J["id"])
    event(J["lease_id"], "job_finished", f"Job {J['id']} {st.lower()}" + ("" if rc is None else f" (exit {rc})"))

def reap():
    for jid, p in list(PROCS.items()):
        rc = p.poll()
        if rc is not None:
            del PROCS[jid]; J = q1("select id, lease_id, state from jobs where id=?", jid)
            if J and J["state"] == "RUNNING": finish(J, rc)
    for J in q("select j.*, l.workdir from jobs j join leases l on l.id=j.lease_id where j.state='RUNNING'"):
        if J["id"] in PROCS or alive(J["pid"]): continue
        # Started before a server restart, so we have no handle on it. Its wrapper left the real exit code in a file.
        ef = Path(J["workdir"] or "/nonexistent") / f".job-{J['id']}.exit"
        try: rc = int(ef.read_text().strip())
        except (OSError, ValueError): rc = None
        finish(J, rc)

def tick():
    with LOCK:
        reap(); t = now()
        for J in q("select * from jobs where state='KILLED' and kill_at is not null and kill_at<=?", t):
            _killpg(J["pid"], signal.SIGKILL); ex("update jobs set kill_at=null where id=?", J["id"])
        for L in q("select * from leases where state='QUEUED' and claimed=0"):   # approved but the guest never showed up
            if t > max(L["start"], L["approved_at"] or 0) + S("claim_minutes") * 60:
                ex("update leases set state='REVOKED', ended_reason='unclaimed', ended_at=? where id=?", t, L["id"])
                event(L["id"], "unclaimed", "Your approved slot expired because you did not open your request page in time. Please request again.")
        for L in busy():
            if L["state"] == "ACTIVE":
                if not L["warned"] and t >= L["end"] - S("warn_seconds"):
                    ex("update leases set warned=1 where id=?", L["id"]); event(L["id"], "ending_soon", f"Ends in about {S('warn_seconds') // 60} minutes.")
                if t >= L["end"]:
                    if running(L["id"]):
                        ex("update leases set state='GRACE', grace_until=? where id=?", t + S("grace_seconds"), L["id"])
                        event(L["id"], "grace_started", f"Time is up but a job is running. Extend or leave within {S('grace_seconds') // 60} minutes.")
                    else: end_lease(L, "completed")
            elif not running(L["id"]): end_lease(L, "completed")
            elif t >= L["grace_until"]: end_lease(L, "no_answer")      # silence never keeps the GPU
        if not busy():
            nxt = q1("select * from leases where state='QUEUED' and claimed=1 and start<=? order by start,id limit 1", t)
            if nxt: activate(nxt)
        ex("update jobs set state='CANCELLED', ended=? where state='QUEUED' and lease_id in (select id from leases where state in ('ENDED','REVOKED'))", t)
        if not S("frozen"):                                              # jobs submitted before the slot began start now (and when a running one frees a place)
            for L in q("select * from leases where state='ACTIVE'"):
                for J in q("select * from jobs where lease_id=? and state='QUEUED' order by id limit ?", L["id"], max(0, MAX_JOBS - len(running(L["id"])))):
                    ex("update jobs set state='RUNNING', started=? where id=?", t, J["id"]); launch(L, J["id"], J["command"], json.loads(J["env"] or "{}"))
        if RETAIN:                                                       # outputs stay downloadable for a day
            for L in q("select * from leases where state in ('ENDED','REVOKED') and cleaned=0 and ended_at<?", t - RETAIN):
                shutil.rmtree(L["workdir"] or "/nonexistent", ignore_errors=True)
                if ISOLATE and L["os_user"]: subprocess.run(["userdel", L["os_user"]], capture_output=True)
                ex("update leases set cleaned=1 where id=?", L["id"])

def start_job(L, command, env):
    if len(running(L["id"])) >= MAX_JOBS: raise api_err(429, "too_many_jobs", f"At most {MAX_JOBS} jobs at once.")
    jid = ex("insert into jobs(lease_id,command,state,started,env) values(?,?,?,?,?)", L["id"], command, "RUNNING", now(), json.dumps(env or {}))
    launch(L, jid, command, env); return jid

def queue_job(L, command, env):
    """Fire-and-forget: accepted before the slot starts, launched by tick() the moment it does."""
    if q1("select count(*) c from jobs where lease_id=? and state='QUEUED'", L["id"])["c"] >= MAX_QUEUED_JOBS: raise api_err(429, "too_many_jobs", f"At most {MAX_QUEUED_JOBS} queued jobs.")
    return ex("insert into jobs(lease_id,command,state,started,env) values(?,?,?,?,?)", L["id"], command, "QUEUED", now(), json.dumps(env or {}))

def launch(L, jid, command, env):
    log = open(WORK / "logs" / f"job-{jid}.log", "wb")
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": L["workdir"], "USER": L["os_user"] or "", "TERM": "dumb", **(env or {}),
         "GPUSLOT_LEASE_END": str(L["end"])}
    # The wrapper records the exit code in the workspace, so it survives a restart of this server.
    cmd = ["bash", "-c", 'bash -lc "$1"; rc=$?; echo $rc > "$2"; exit $rc', "sh", command, str(Path(L["workdir"]) / f".job-{jid}.exit")]
    if ISOLATE:   # run as the lease user, capped (process count, single-file size, no core dumps), and low CPU priority
        cmd = user_cmd(L, ["prlimit", f"--nproc={MAX_PROCS}", f"--fsize={int(MAX_FILE_GB * 2**30)}", "--core=0", "--", "nice", "-n", "5"] + cmd)
    p = subprocess.Popen(cmd, cwd=L["workdir"], env=e, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    PROCS[jid] = p; ex("update jobs set pid=? where id=?", p.pid, jid)

def user_cmd(L, argv):
    """Run argv as the lease's Linux user. File access for the API goes through this, so the OS (not path checks alone) decides."""
    if not ISOLATE: return argv
    pw = pwd.getpwnam(L["os_user"])
    return ["setpriv", "--reuid", str(pw.pw_uid), "--regid", str(pw.pw_gid), "--clear-groups", "--"] + argv

def is_miner(comm): return comm.strip().lower().startswith(MINERS)

def hex_ip(h):
    """/proc/net/tcp stores each 32-bit word of the address little-endian."""
    a = ipaddress.ip_address(b"".join(bytes.fromhex(h[i:i + 8])[::-1] for i in range(0, len(h), 8)))
    return a.ipv4_mapped or a if a.version == 6 else a

def scan_conns(lid, uid, tcp4, tcp6):
    """Logs the public destinations a lease user is connected to. Returns the new ones on a mining-pool port.
    This is visibility, not blocking: this container has no firewall tooling."""
    flagged = []
    for text in (tcp4, tcp6):
        for line in text.splitlines()[1:]:
            f = line.split()
            if len(f) < 8 or f[3] not in ("01", "02") or int(f[7]) != uid: continue    # established or connecting, owned by this lease user
            h, p = f[2].split(":"); ip, port = hex_ip(h), int(p, 16)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified: continue
            if q1("select 1 x from conns where lease_id=? and ip=? and port=?", lid, str(ip), port):
                ex("update conns set last=? where lease_id=? and ip=? and port=?", now(), lid, str(ip), port); continue
            if q1("select count(*) c from conns where lease_id=?", lid)["c"] >= 500: continue      # a port scanner must not grow the table forever
            bad = int(port in MINER_PORTS); ex("insert into conns values(?,?,?,?,?,?)", lid, str(ip), port, now(), now(), bad)
            if bad: flagged.append((str(ip), port))
    return flagged

def scan_network(L):
    try: uid = pwd.getpwnam(L["os_user"]).pw_uid; t4, t6 = Path("/proc/net/tcp").read_text(), Path("/proc/net/tcp6").read_text()
    except (KeyError, OSError): return
    for ip, port in scan_conns(L["id"], uid, t4, t6):
        why = f"Connected to {ip}:{port}, a common crypto-mining pool port."
        event(L["id"], "suspicious", why); audit("watchdog", "suspicious", f"lease {L['id']}: {why}"); tell_admin("GPU Slot: suspicious", f"Lease {L['id']}: {why}")

def watchdog():
    """Kills jobs that blow a per-lease budget. Runs outside the DB lock (du/ps can be slow)."""
    global _wd, _wd_disk
    if time.monotonic() - _wd < WD_INTERVAL: return
    _wd = time.monotonic(); disk = time.monotonic() - _wd_disk >= DISK_INTERVAL
    if disk: _wd_disk = time.monotonic()
    for L in busy():
        jobs = running(L["id"])
        def trip(why, kind="limit", L=L, jobs=jobs):
            for J in jobs: kill_job(J)
            event(L["id"], kind, why); audit("watchdog", kind, f"lease {L['id']}: {why}"); tell_admin(f"GPU Slot: {kind}", f"Lease {L['id']}: {why}")
        for J in jobs:
            f = WORK / "logs" / f"job-{J['id']}.log"
            if f.exists() and f.stat().st_size > MAX_LOG_MB * 2**20: trip(f"Job {J['id']} wrote more than {MAX_LOG_MB:g} MB of log output and was stopped."); break
        if ISOLATE and L["os_user"]:
            scan_network(L)
            rows = [x.split(None, 1) for x in subprocess.run(["ps", "-u", L["os_user"], "-o", "rss=,comm="], capture_output=True, text=True).stdout.splitlines() if x.strip()]
            if any(is_miner(r[-1]) for r in rows):     # kills everything the user owns: a miner may have been started by a job that already exited
                subprocess.run(["pkill", "-KILL", "-u", L["os_user"]], capture_output=True); trip("A crypto-miner process was found and stopped.", "suspicious"); continue
            if jobs and sum(int(r[0]) for r in rows) / 2**20 > MAX_RAM_GB: trip(f"Memory use passed {MAX_RAM_GB:g} GB; jobs were stopped."); continue
        if not jobs: continue
        if disk and L["workdir"]:
            try: kb = int(subprocess.run(["du", "-sk", L["workdir"]], capture_output=True, text=True, timeout=30).stdout.split()[0])
            except Exception: continue
            if kb / 2**20 > MAX_DISK_GB: trip(f"Workspace passed {MAX_DISK_GB:g} GB; jobs were stopped. Delete files before starting again.")
    if ISOLATE: sweep_orphans()
_wd = _wd_disk = 0.0

def sweep_orphans():
    """Anything still running as a lease user whose lease is over (or never existed) is killed. Covers server restarts and stubborn jobs."""
    t = now(); keep = {L["os_user"] for L in busy()} | {L["os_user"] for L in q("select os_user from leases where ended_at>?", t - KILL_GRACE - 3)}
    out = subprocess.run(["ps", "-eo", "user:32=,pid="], capture_output=True, text=True).stdout.splitlines()
    pids = [p for u, p in (l.split(None, 1) for l in out if l.strip()) if re.fullmatch(re.escape(USER_PREFIX) + r"\d+", u) and u not in keep]
    if pids:
        subprocess.run(["kill", "-KILL"] + pids, capture_output=True); audit("watchdog", "orphan_swept", f"{len(pids)} process(es)")

_bk = [0.0]
def backup():
    if not BACKUP_DIR or time.time() - _bk[0] < 3600: return
    _bk[0] = time.time(); d = Path(BACKUP_DIR); d.mkdir(parents=True, exist_ok=True)
    dst = sqlite3.connect(d / f"gpuslot-{time.strftime('%Y%m%d%H', time.gmtime())}.db")
    with LOCK: db.backup(dst)
    dst.close()
    for old in sorted(d.glob("gpuslot-*.db"))[:-48]: old.unlink()

# ---------- helpers ----------
def api_err(status, code, detail=""): return HTTPException(status, {"error": code, "detail": detail})

def pub(L):
    if not L: return None
    d = {k: L[k] for k in ("id", "start", "end", "state", "extensions", "grace_until", "ext_pending", "ended_reason")}
    d["seconds_left"] = max(0, L["end"] - now()) if L["state"] in ("ACTIVE", "GRACE") else None
    return d

def short_name(n):
    p = n.split(); return p[0] + (f" {p[-1][0]}." if len(p) > 1 else "")

LAST_TICK = [time.time()]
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
            try: tick(); watchdog(); backup(); LAST_TICK[0] = time.time()
            except Exception as e: print("tick error:", e, flush=True)
    if E("GS_TICK", "1") == "1": threading.Thread(target=loop, daemon=True).start()
    yield
    stop.set()

HEADERS = {"Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
           "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}
class SecurityHeaders:
    """Plain ASGI middleware (not BaseHTTPMiddleware) so streaming responses and client disconnects behave."""
    def __init__(self, app): self.app = app
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http": return await self.app(scope, receive, send)
        path = scope["path"]
        async def snd(m):
            if m["type"] == "http.response.start":
                h = MutableHeaders(scope=m)
                if not path.startswith(("/docs", "/redoc")):                         # Swagger UI loads scripts from a CDN
                    for k, v in HEADERS.items(): h[k] = v
                h["Cache-Control"] = "no-store" if path.startswith(("/api", "/v1", "/metrics", "/healthz")) else "no-cache"   # static files revalidate, so a deploy is never masked
            await send(m)
        await self.app(scope, receive, snd)

app = FastAPI(title="GPU Slot", lifespan=lifespan)
app.add_middleware(SecurityHeaders)

# --- public / guest ---
class NewRequest(BaseModel):
    name: str; email: str; purpose: str; hours: float; preferred_start: Optional[int] = None
    website: str = ""                                     # honeypot: real users never see or fill this
    agree: Optional[bool] = None                          # acceptable-use box. None = an older page that has no box (accepted, unstamped); False = refused

HITS: dict[str, list[float]] = defaultdict(list)
def too_many(key, limit, window):
    """True once `key` has been seen `limit` times within `window` seconds (and records this hit)."""
    t = time.time(); HITS[key] = [x for x in HITS[key] if t - x < window]
    if len(HITS[key]) >= limit: return True
    HITS[key].append(t); return False

def notice():
    b = q1("select v from settings where k='banner'"); return {"banner": b["v"] if b else "", "frozen": bool(S("frozen"))}

@app.get("/api/status")
def status():
    cur = q1("select l.*, r.name from leases l join requests r on r.id=l.request_id where l.state in ('ACTIVE','GRACE')")
    queue, est = q("select l.id, l.start, l.end, r.name from leases l join requests r on r.id=l.request_id where l.state='QUEUED' order by l.start, l.id"), schedule()
    return {"now": now(), "gpu": gpu_info(), "max_hours": S("max_hours"), "min_hours": S("min_hours"), **notice(),
            "current": cur and {"who": short_name(cur["name"]), "start": cur["start"], "ends": cur["end"], "state": cur["state"]},
            "queue": [{"who": short_name(x["name"]), "start": est[x["id"]][0], "end": est[x["id"]][1]} for x in queue]}

@app.post("/api/requests", status_code=201)
def new_request(r: NewRequest, request: Request):
    ip = request.client.host if request.client else "?"
    if r.website: return {"gtoken": secrets.token_urlsafe(16)}      # bot: pretend it worked, store nothing
    if too_many("req:" + ip, 5, 3600): raise api_err(429, "slow_down", "Too many requests from your network. Try again later.")
    name, email, purpose = r.name.strip(), r.email.strip().lower(), r.purpose.strip()
    if not (1 <= len(name) <= 80 and 3 <= len(purpose) <= 500): raise api_err(400, "invalid", "Name and purpose are required.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): raise api_err(400, "invalid", "Enter a valid email.")
    if not S("min_hours") <= r.hours <= S("max_hours"): raise api_err(400, "invalid", f"Hours must be between {S('min_hours'):g} and {S('max_hours'):g}.")
    if r.agree is False: raise api_err(400, "invalid", "Please accept the acceptable-use terms.")
    if q1("select 1 x from blocked where email=?", email): raise api_err(403, "blocked", "This email cannot request access.")
    if q1("select count(*) c from requests where status='PENDING'")["c"] >= S("max_pending"): raise api_err(503, "queue_full", "Too many requests waiting. Try again later.")
    if q1("select count(*) c from requests where email=? and status='PENDING'", email)["c"] >= 3:
        raise api_err(429, "too_many_pending", "You already have pending requests.")
    g = secrets.token_urlsafe(16)
    ex("insert into requests(name,email,purpose,hours,preferred_start,status,gtoken,created,aup_at) values(?,?,?,?,?,?,?,?,?)",
       name, email, purpose, r.hours, r.preferred_start, "PENDING", g, now(), now() if r.agree else None)
    tell_admin(f"GPU Slot: request from {name}", f"{name} <{email}> wants {r.hours:g} h.\n{purpose}\n\n{PUBLIC_URL}/#/admin")
    return {"gtoken": g}

def guest_req(g):
    r = q1("select * from requests where gtoken=?", g)
    if not r: raise api_err(404, "not_found", "Unknown request link.")
    L = q1("select * from leases where request_id=?", r["id"])
    if L and L["state"] == "QUEUED" and not L["claimed"]:   # opening the page is the check-in: only present guests take the GPU
        ex("update leases set claimed=1, seen_at=? where id=?", now(), L["id"]); L["claimed"] = 1
    return r, L

@app.get("/api/guest/{g}")
def guest_view(g: str):
    r, L = guest_req(g)
    out = {"now": now(), "request": {k: r[k] for k in ("name", "purpose", "hours", "status", "deny_reason")}, "lease": pub(L),
           "key_ready": bool(L and L["key_reveal"]), "jobs": [], "events": [],
           **notice(), "can_download": bool(L and L["workdir"] and not L["cleaned"])}
    if L:
        out["jobs"] = q("select id,command,state,exit_code,started,ended from jobs where lease_id=? order by id desc limit 20", L["id"])
        out["events"] = q("select id,ts,kind,msg from events where lease_id=? order by id desc limit 20", L["id"])
        if L["state"] == "QUEUED": out["lease"]["start"], out["lease"]["end"] = schedule()[L["id"]]
        if L["state"] == "QUEUED": out["position"] = q1("select count(*) c from leases where state='QUEUED' and (start,id)<(?,?)", L["start"], L["id"])["c"] + 1
    return out

@app.post("/api/guest/{g}/reveal-key")
def reveal_key(g: str):
    _, L = guest_req(g)
    if not L or not L["key_reveal"]: raise api_err(404, "no_key", "The key was already shown. Ask the admin to reissue it.")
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
FAILS: dict[str, list[float]] = defaultdict(list)
class Login(BaseModel): password: str; code: str = ""

def hash_password(p):
    salt = os.urandom(16); return "scrypt$" + salt.hex() + "$" + hashlib.scrypt(p.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()

def password_ok(p):
    if ADMIN_PASSWORD_HASH:
        _, salt, h = ADMIN_PASSWORD_HASH.split("$")
        return hmac.compare_digest(hashlib.scrypt(p.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32).hex(), h)
    return bool(ADMIN_PASSWORD) and hmac.compare_digest(p.encode(), ADMIN_PASSWORD.encode())

def totp(secret, t):
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8)); h = hmac.new(key, struct.pack(">Q", int(t // 30)), "sha1").digest()
    o = h[-1] & 15; return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7fffffff) % 10**6:06d}"

def totp_ok(code): return not ADMIN_TOTP or any(hmac.compare_digest(totp(ADMIN_TOTP, now() + d * 30), code.strip()) for d in (-1, 0, 1))

@app.get("/api/admin/login-info")
def login_info(): return {"totp": bool(ADMIN_TOTP)}

@app.post("/api/admin/login")
def admin_login(l: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    t = time.time()
    for k in (ip, "*"): FAILS[k] = [x for x in FAILS[k] if t - x < (300 if k == ip else 600)]
    # Per-IP lock, plus a global one: behind a tunnel the "IP" may be forgeable, so guessing must be slow for everyone.
    if len(FAILS[ip]) >= 5 or len(FAILS["*"]) >= 20: raise api_err(429, "too_many_attempts", "Try again in a few minutes.")
    if not (password_ok(l.password) and totp_ok(l.code)):
        FAILS[ip].append(t); FAILS["*"].append(t); time.sleep(0.4); raise api_err(401, "bad_password", "Wrong password or code.")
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
    admin(gs_admin); est = schedule()
    return {"now": now(), "gpu": gpu_info(),
            "pending": q("select id,name,email,purpose,hours,preferred_start,created from requests where status='PENDING' order by id"),
            "leases": [dict(pub(L), name=L["name"], purpose=L["purpose"], claimed=L["claimed"], email=L["email"], **({"start": est[L["id"]][0], "end": est[L["id"]][1]} if L["state"] == "QUEUED" else {})) for L in q(
                """select l.*, r.name, r.purpose, r.email from leases l join requests r on r.id=l.request_id
                   where l.state in ('QUEUED','ACTIVE','GRACE') or l.ended_at>? order by l.start desc limit 30""", now() - 86400)],
            "jobs": q("select j.id,j.lease_id,j.command,j.started from jobs j where j.state='RUNNING'"),
            "audit": q("select ts,actor,action,detail from audit order by id desc limit 40"),
            "blocked": q("select email from blocked order by email"), "settings": {k: S(k) for k in DEFAULTS}, "limits": LIMITS,
            "mail": bool(SMTP["host"]), "totp": bool(ADMIN_TOTP), "push": bool(PUSH_URL), **notice(), "tick_age": round(time.time() - LAST_TICK[0], 1),
            "conns": q("select lease_id, ip, port, flagged from conns where lease_id in (select id from leases where state in ('ACTIVE','GRACE')) order by flagged desc, last desc limit 60")}

class Approve(BaseModel): hours: Optional[float] = None; start: Optional[int] = None
@app.post("/api/admin/requests/{rid}/approve")
def approve(rid: int, a: Approve, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        r = q1("select * from requests where id=? and status='PENDING'", rid)
        if not r: raise api_err(404, "not_found", "No such pending request.")
        hours = a.hours or r["hours"]
        if not S("min_hours") <= hours <= S("max_hours"): raise api_err(400, "invalid", f"Hours must be between {S('min_hours'):g} and {S('max_hours'):g}.")
        lid = make_lease(r, hours, next_start(a.start or r["preferred_start"], hours))
        audit("admin", "approve", f"{r['name']} {hours:g}h lease {lid}")
        NOTIFY(r["email"], "GPU Slot: your request was approved", f"Hi {r['name']},\n\nApproved for {hours:g} h. Open your page to claim the slot and get your API key:\n{PUBLIC_URL}/#/g/{r['gtoken']}\n")
        tick(); return {"lease": lid}

class Deny(BaseModel): reason: str = ""
@app.post("/api/admin/requests/{rid}/deny")
def deny(rid: int, d: Deny, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    r = q1("select * from requests where id=? and status='PENDING'", rid)
    if not r: raise api_err(404, "not_found")
    ex("update requests set status='DENIED', deny_reason=? where id=?", d.reason[:300], rid); audit("admin", "deny", str(rid))
    NOTIFY(r["email"], "GPU Slot: request not approved", f"Hi {r['name']},\n\nYour request was not approved. {d.reason[:300]}\n"); return {"ok": True}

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

@app.post("/api/admin/leases/{lid}/reissue-key")
def reissue_key(lid: int, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        L = q1("select * from leases where id=? and state in ('QUEUED','ACTIVE','GRACE')", lid)
        if not L: raise api_err(404, "not_found", "No live lease with that id.")
        key = "gs_" + secrets.token_urlsafe(24)           # the old key stops working immediately
        ex("update leases set key_hash=?, key_reveal=? where id=?", sha(key), key, lid)
        event(lid, "key_reissued", "A new API key was issued. Open your page to reveal it; the old key no longer works.")
        audit("admin", "reissue_key", str(lid)); return {"ok": True}

class Adjust(BaseModel): minutes: int
@app.post("/api/admin/leases/{lid}/adjust")
def adjust(lid: int, a: Adjust, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    with LOCK:
        L = q1("select * from leases where id=? and state in ('QUEUED','ACTIVE','GRACE')", lid)
        if not L: raise api_err(404, "not_found")
        new_end = L["end"] + a.minutes * 60
        floor = now() + 60 if L["state"] != "QUEUED" else L["start"] + 900
        if new_end < floor: raise api_err(400, "invalid", "That would end the slot too soon. Use End instead.")
        ex("update leases set end=?, state=case when state='GRACE' and ?>? then 'ACTIVE' else state end, warned=0 where id=?", new_end, new_end, now(), lid)
        if L["state"] == "GRACE" and new_end > now(): ex("update leases set grace_until=null where id=?", lid)
        event(lid, "extended", f"The admin changed your time by {a.minutes:+d} minutes.")
        audit("admin", "adjust", f"lease {lid} {a.minutes:+d} min"); return {"ok": True}

class Email(BaseModel): email: str
@app.post("/api/admin/block")
def block(e: Email, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin); em = e.email.strip().lower()
    with LOCK:
        ex("insert or ignore into blocked values(?,?)", em, now())
        ex("update requests set status='DENIED', deny_reason='Blocked' where email=? and status='PENDING'", em)
        for L in q("select l.* from leases l join requests r on r.id=l.request_id where r.email=? and l.state in ('QUEUED','ACTIVE','GRACE')", em):
            if L["state"] == "QUEUED": ex("update leases set state='REVOKED', ended_reason='admin', ended_at=? where id=?", now(), L["id"])
            else: end_lease(L, "admin")
        audit("admin", "block", em); tick(); return {"ok": True}

@app.post("/api/admin/unblock")
def unblock(e: Email, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin); ex("delete from blocked where email=?", e.email.strip().lower()); audit("admin", "unblock", e.email); return {"ok": True}

class Settings(BaseModel): values: dict[str, float]
@app.post("/api/admin/settings")
def set_settings(s_: Settings, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    for k, v in s_.values.items():
        if k not in DEFAULTS: raise api_err(400, "invalid", f"Unknown setting {k}.")
        lo, hi = LIMITS[k]
        if not lo <= v <= hi: raise api_err(400, "invalid", f"{k} must be between {lo:g} and {hi:g}.")
    for k, v in s_.values.items(): ex("insert or replace into settings values(?,?)", k, str(v))
    audit("admin", "settings", ", ".join(f"{k}={v:g}" for k, v in s_.values.items())); return {"ok": True}

@app.post("/api/admin/jobs/{jid}/kill")
def admin_kill(jid: int, gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin)
    J = q1("select * from jobs where id=?", jid)
    if not J: raise api_err(404, "not_found")
    kill_job(J); audit("admin", "kill_job", str(jid)); return {"ok": True}

# --- agent API (Bearer key) ---
def lease_for(authorization, allow_ended=False, allow_queued=False):
    if not authorization or not authorization.lower().startswith("bearer "): raise api_err(401, "missing_key", "Send Authorization: Bearer <key>.")
    L = q1("select * from leases where key_hash=?", sha(authorization[7:].strip()))
    if not L: raise api_err(401, "invalid_key", "Unknown API key.")
    if too_many(f"key:{L['id']}", KEY_RATE, 60): raise api_err(429, "rate_limited", "Too many calls this minute. Poll less often.")
    if L["state"] == "QUEUED" and not allow_queued: raise api_err(403, "lease_not_active", f"Your slot starts at {L['start']} (unix).")
    if L["state"] in ("ENDED", "REVOKED") and not allow_ended: raise api_err(403, "lease_ended", "Your slot has ended.")
    return L

@app.get("/v1/lease")
def v1_lease(authorization: Optional[str] = Header(None)): return pub(lease_for(authorization, True))

class NewJob(BaseModel): command: str; env: Optional[dict[str, str]] = None
@app.post("/v1/jobs", status_code=201)
def v1_submit(j: NewJob, authorization: Optional[str] = Header(None)):
    with LOCK:
        L = lease_for(authorization, allow_queued=True)
        if S("frozen"): raise api_err(403, "frozen", "The admin has paused new jobs for now.")
        if L["state"] not in ("ACTIVE", "QUEUED"): raise api_err(403, "lease_in_grace", "Time is up; no new jobs. Extend or finish.")
        if not 1 <= len(j.command) <= 10000: raise api_err(400, "invalid", "Command required.")
        audit(f"lease {L['id']}", "job_submit", j.command[:120])
        if L["state"] == "QUEUED": return {"id": queue_job(L, j.command, j.env), "state": "QUEUED"}
        return {"id": start_job(L, j.command, j.env), "state": "RUNNING"}

@app.get("/v1/jobs")
def v1_jobs(authorization: Optional[str] = Header(None)):
    return q("select id,command,state,exit_code,started,ended from jobs where lease_id=? order by id desc", lease_for(authorization, True, True)["id"])

def own_job(L, jid):
    J = q1("select * from jobs where id=? and lease_id=?", jid, L["id"])
    if not J: raise api_err(404, "not_found", "No such job in your lease.")
    return J

@app.get("/v1/jobs/{jid}")
def v1_job(jid: int, authorization: Optional[str] = Header(None)): return own_job(lease_for(authorization, True, True), jid)

@app.get("/v1/jobs/{jid}/logs")
def v1_logs(jid: int, offset: int = 0, authorization: Optional[str] = Header(None)):
    own_job(lease_for(authorization, True), jid); return read_log(jid, offset)

@app.post("/v1/jobs/{jid}/kill")
def v1_kill(jid: int, authorization: Optional[str] = Header(None)):
    kill_job(own_job(lease_for(authorization, allow_queued=True), jid)); audit("lease key", "job_kill", str(jid)); return {"ok": True}

@app.post("/v1/lease/extend")
def v1_extend(authorization: Optional[str] = Header(None)):
    with LOCK: return {"result": request_extension(lease_for(authorization))}

@app.get("/v1/events")
def v1_events(since: int = 0, authorization: Optional[str] = Header(None)):
    return q("select id,ts,kind,msg from events where lease_id=? and id>? order by id", lease_for(authorization, True)["id"], since)

@app.put("/v1/files/{path:path}")
async def v1_put(path: str, request: Request, authorization: Optional[str] = Header(None)):
    L = lease_for(authorization); p = safe_path(L, path)
    if int(request.headers.get("content-length") or 0) > MAX_UPLOAD: raise api_err(413, "too_large", f"Max {MAX_UPLOAD // 2**20} MB per file.")
    # The copy runs as the lease user: a symlink swapped in mid-request cannot make the root server write outside the workspace.
    proc = subprocess.Popen(user_cmd(L, ["sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1.part" && mv "$1.part" "$1"', "sh", str(p)]),
                            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=L["workdir"])
    n = 0
    try:
        async for chunk in request.stream():
            n += len(chunk)
            if n > MAX_UPLOAD: raise api_err(413, "too_large", f"Max {MAX_UPLOAD // 2**20} MB per file.")
            proc.stdin.write(chunk)
        proc.stdin.close()
    except BaseException:
        proc.kill(); proc.wait(); raise
    if proc.wait() != 0: raise api_err(400, "write_failed", "Could not write that path inside your workspace.")
    return {"bytes": n}

@app.get("/v1/files/{path:path}")
def v1_get(path: str, authorization: Optional[str] = Header(None)):
    L = lease_for(authorization, True); p = safe_path(L, path)
    if subprocess.run(user_cmd(L, ["test", "-f", str(p)]), cwd=L["workdir"]).returncode != 0: raise api_err(404, "not_found", "No such file.")
    proc = subprocess.Popen(user_cmd(L, ["cat", str(p)]), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=L["workdir"])
    def stream():
        try:
            while chunk := proc.stdout.read(65536): yield chunk
        finally: proc.stdout.close(); proc.wait()
    return StreamingResponse(stream(), media_type="application/octet-stream")

@app.get("/v1/stream")
async def v1_stream(request: Request, since: int = 0, authorization: Optional[str] = Header(None)):
    """Server-sent events: the lease's events as they happen (same data as /v1/events, pushed). Ends once the lease is over and everything was sent."""
    lid = lease_for(authorization, allow_ended=True, allow_queued=True)["id"]
    async def gen():
        last = since
        while not await request.is_disconnected():
            rows = await run_in_threadpool(q, "select id,ts,kind,msg from events where lease_id=? and id>? order by id", lid, last)
            for r in rows: last = r["id"]; yield f"id: {r['id']}\nevent: {r['kind']}\ndata: {json.dumps(r)}\n\n"
            if not rows and (await run_in_threadpool(q1, "select state from leases where id=?", lid))["state"] in ("ENDED", "REVOKED"): return
            if not rows: yield ": ping\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

def archive_response(L):
    """Everything in the workspace as one .tar.gz, read as the lease user."""
    if not L["workdir"] or L["cleaned"] or not Path(L["workdir"]).exists(): raise api_err(404, "not_found", "There is no workspace to download.")
    proc = subprocess.Popen(user_cmd(L, ["tar", "czf", "-", "-C", L["workdir"], "."]), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def stream():
        try:
            while chunk := proc.stdout.read(65536): yield chunk
        finally: proc.stdout.close(); proc.wait()
    return StreamingResponse(stream(), media_type="application/gzip", headers={"Content-Disposition": f'attachment; filename="gpuslot-lease{L["id"]}.tar.gz"'})

@app.get("/v1/archive")
def v1_archive(authorization: Optional[str] = Header(None)): return archive_response(lease_for(authorization, allow_ended=True))

@app.get("/api/guest/{g}/archive")
def guest_archive(g: str):
    _, L = guest_req(g)
    if not L: raise api_err(404, "not_found")
    return archive_response(L)

@app.get("/api/guest/{g}/calendar.ics")
def guest_ics(g: str):
    _, L = guest_req(g)
    if not L or L["state"] == "REVOKED": raise api_err(404, "not_found", "There is no slot to add.")
    z = lambda t: time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))
    if L["state"] == "QUEUED": L["start"], L["end"] = schedule()[L["id"]]
    body = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//GPU Slot//EN", "BEGIN:VEVENT", f"UID:lease-{L['id']}@gpuslot", f"DTSTAMP:{z(now())}",
                         f"DTSTART:{z(L['start'])}", f"DTEND:{z(L['end'])}", "SUMMARY:GPU Slot (shared A100)", f"DESCRIPTION:Your page: {PUBLIC_URL}/#/g/{g}", "END:VEVENT", "END:VCALENDAR", ""])
    return Response(body, media_type="text/calendar", headers={"Content-Disposition": 'attachment; filename="gpu-slot.ics"'})

class Notice(BaseModel): frozen: bool; banner: str = ""
@app.post("/api/admin/notice")
def set_notice(n: Notice, gs_admin: Optional[str] = Cookie(None)):
    """Kill switch: frozen stops new and queued jobs starting (running ones continue). The banner shows on every page."""
    admin(gs_admin)
    ex("insert or replace into settings values('frozen', ?)", "1" if n.frozen else "0"); ex("insert or replace into settings values('banner', ?)", n.banner.strip()[:300])
    audit("admin", "notice", f"frozen={int(n.frozen)} banner={n.banner.strip()[:60]!r}"); return {"ok": True}

@app.get("/api/admin/audit/verify")
def audit_verify(gs_admin: Optional[str] = Cookie(None)):
    admin(gs_admin); bad = verify_audit(); return {"ok": bad is None, "first_bad_id": bad, "entries": q1("select count(*) c from audit")["c"]}

@app.get("/healthz")
def healthz():
    q1("select 1 x"); age = time.time() - LAST_TICK[0]; ok = E("GS_TICK", "1") != "1" or age < 30      # a stuck lease timer is the failure that matters
    return JSONResponse({"ok": ok, "tick_age": round(age, 1)}, status_code=200 if ok else 503)

@app.get("/metrics")
def metrics(authorization: Optional[str] = Header(None), gs_admin: Optional[str] = Cookie(None)):
    """Prometheus text format. Needs the admin cookie or GS_METRICS_TOKEN as a bearer token."""
    if not (METRICS_TOKEN and hmac.compare_digest((authorization or "").encode(), f"Bearer {METRICS_TOKEN}".encode())): admin(gs_admin)
    g, out = gpu_info(), []
    for name, rows in (("leases", q("select state, count(*) c from leases group by state")), ("jobs", q("select state, count(*) c from jobs group by state"))):
        out += [f"# TYPE gpuslot_{name} gauge"] + [f'gpuslot_{name}{{state="{r["state"]}"}} {r["c"]}' for r in rows]
    out += ["# TYPE gpuslot_events_total counter"] + [f'gpuslot_events_total{{kind="{r["kind"]}"}} {r["c"]}' for r in q("select kind, count(*) c from events where kind in ('limit','suspicious','unclaimed') group by kind")]
    out += [f"gpuslot_tick_age_seconds {time.time() - LAST_TICK[0]:.1f}"] + ([f"gpuslot_gpu_utilization_percent {g['util']}", f"gpuslot_gpu_memory_used_mib {g['mem_used']}"] if g else [])
    return PlainTextResponse("\n".join(out) + "\n")

STATIC = Path(__file__).parent / "static"
@app.get("/AGENTS.md")
def agents_md(): return FileResponse(STATIC / "AGENTS.md", media_type="text/markdown")
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")


if __name__ == "__main__":   # python app.py hashpw | totp-new
    if sys.argv[1:] == ["hashpw"]:
        import getpass; print("GS_ADMIN_PASSWORD_HASH=" + hash_password(getpass.getpass("New admin password: ")))
    elif sys.argv[1:] == ["totp-new"]:
        print("GS_ADMIN_TOTP=" + base64.b32encode(os.urandom(10)).decode())
    else: print("usage: python app.py hashpw | totp-new")
