import io, ipaddress, json, os, socket, sqlite3, subprocess, sys, tarfile, threading, time
import pytest
from fastapi.testclient import TestClient
import app as A
A.MAILS = []
A.NOTIFY = lambda to, subj, body: A.MAILS.append((to, subj, body))

@pytest.fixture
def c(tmp_path):
    A.connect(str(tmp_path / "t.db")); A.OFFSET[0] = 0; A.PROCS.clear(); A._gpu[0] = 0; A.FAILS.clear(); A.HITS.clear(); A.MAILS.clear(); A._wd = A._wd_disk = 0
    cl = TestClient(A.app)
    assert cl.post("/api/admin/login", json={"password": "pw"}).status_code == 200
    return cl

def guest(c, name="Ann Rao", hours=1):
    return c.post("/api/requests", json=dict(name=name, email=f"{name[:3].lower()}@x.com", purpose="train a model", hours=hours)).json()["gtoken"]

def approved(c, name="Ann Rao", hours=1):
    g = guest(c, name, hours)
    rid = c.get("/api/admin/board").json()["pending"][-1]["id"]
    assert c.post(f"/api/admin/requests/{rid}/approve", json={}).status_code == 200
    key = c.post(f"/api/guest/{g}/reveal-key").json()["key"]       # opening the page claims the slot
    A.tick()
    return g, {"Authorization": f"Bearer {key}"}

def jump(secs): A.OFFSET[0] += secs; A.tick()
def state(c, g): return c.get(f"/api/guest/{g}").json()["lease"]["state"]
def wait_job(c, h, jid, want=("SUCCEEDED", "FAILED", "KILLED")):
    for _ in range(50):
        A.tick(); j = c.get(f"/v1/jobs/{jid}", headers=h).json()
        if j["state"] in want: return j
        time.sleep(0.1)
    raise AssertionError(j)

def test_key_works_only_while_lease_is_active(c):
    g = guest(c)
    assert c.get("/api/guest/" + g).json()["request"]["status"] == "PENDING"
    g2, h = approved(c, "Bob Roy")
    assert c.get("/v1/lease", headers=h).json()["state"] == "ACTIVE"
    assert c.post(f"/api/guest/{g2}/reveal-key").status_code == 404                 # key is shown once
    assert c.get("/v1/lease", headers={"Authorization": "Bearer nope"}).status_code == 401
    c.post("/api/admin/leases/1/end")
    r = c.get("/v1/lease", headers=h); assert r.json()["state"] == "ENDED"           # status readable...
    assert c.post("/v1/jobs", headers=h, json={"command": "true"}).json()["detail"]["error"] == "lease_ended"   # ...but no new work

def test_handoff_to_next_guest(c):
    g1, h1 = approved(c, "Ann Rao"); g2, h2 = approved(c, "Bob Roy")
    assert state(c, g2) == "QUEUED" and c.get(f"/api/guest/{g2}").json()["position"] == 1
    assert c.get("/v1/lease", headers=h2).json()["detail"]["error"] == "lease_not_active"
    jump(3601)
    assert state(c, g1) == "ENDED" and state(c, g2) == "ACTIVE"
    assert c.get("/v1/lease", headers=h2).status_code == 200
    assert c.post("/v1/jobs", headers=h1, json={"command": "true"}).status_code == 403

def test_running_job_at_expiry_asks_then_leave_kills_and_hands_off(c):
    g1, h1 = approved(c, "Ann Rao"); g2, _ = approved(c, "Bob Roy")
    jid = c.post("/v1/jobs", headers=h1, json={"command": "sleep 60"}).json()["id"]
    pid = c.get(f"/v1/jobs/{jid}", headers=h1).json()["pid"]
    jump(3601)
    assert state(c, g1) == "GRACE"
    assert c.post("/v1/jobs", headers=h1, json={"command": "true"}).status_code == 403          # no new jobs in grace
    assert c.post(f"/api/guest/{g1}/answer", json={"answer": "leave"}).json()["result"] == "left"
    assert wait_job(c, h1, jid)["state"] == "KILLED"
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError): os.kill(pid, 0)                                     # really dead
    assert state(c, g1) == "ENDED" and state(c, g2) == "ACTIVE"

def test_silence_counts_as_leave(c):
    g1, h1 = approved(c); c.post("/v1/jobs", headers=h1, json={"command": "sleep 60"})
    jump(3601); assert state(c, g1) == "GRACE"
    jump(A.S("grace_seconds") + 1); assert state(c, g1) == "ENDED"
    assert c.get(f"/api/guest/{g1}").json()["lease"]["ended_reason"] == "no_answer"

def test_extend_is_automatic_when_nobody_waits_and_capped(c):
    g, h = approved(c); c.post("/v1/jobs", headers=h, json={"command": "sleep 60"})
    jump(3601); assert state(c, g) == "GRACE"
    assert c.post(f"/api/guest/{g}/answer", json={"answer": "extend"}).json()["result"] == "granted"
    assert state(c, g) == "ACTIVE" and c.get(f"/api/guest/{g}").json()["lease"]["seconds_left"] > 3000
    assert c.post("/v1/lease/extend", headers=h).json()["result"] == "granted"
    assert c.post("/v1/lease/extend", headers=h).json()["result"] == "max_extensions"

def test_extend_needs_admin_when_someone_is_waiting(c):
    g1, h1 = approved(c, "Ann Rao"); g2, _ = approved(c, "Bob Roy")
    c.post("/v1/jobs", headers=h1, json={"command": "sleep 60"}); jump(3601)
    assert c.post(f"/api/guest/{g1}/answer", json={"answer": "extend"}).json()["result"] == "pending_admin"
    assert state(c, g1) == "GRACE"
    assert c.post("/api/admin/leases/1/extension", json={"approve": True}).status_code == 200
    assert state(c, g1) == "ACTIVE" and state(c, g2) == "QUEUED"
    jump(3601); c.post(f"/api/guest/{g1}/answer", json={"answer": "extend"})
    assert c.post("/api/admin/leases/1/extension", json={"approve": False}).status_code == 200
    assert state(c, g1) == "ENDED" and state(c, g2) == "ACTIVE"

def test_job_output_files_and_exit_code(c):
    g, h = approved(c)
    assert c.put("/v1/files/in.txt", headers=h, content=b"hello").json()["bytes"] == 5
    jid = c.post("/v1/jobs", headers=h, json={"command": "cat in.txt; echo $MYVAR; echo out > o.txt; exit 3", "env": {"MYVAR": "v1"}}).json()["id"]
    assert wait_job(c, h, jid)["exit_code"] == 3
    assert "hello" in c.get(f"/v1/jobs/{jid}/logs", headers=h).json()["text"]
    assert c.get("/v1/files/o.txt", headers=h).content == b"out\n"

def test_security_boundaries(c):
    g1, h1 = approved(c, "Ann Rao")
    assert c.get("/v1/files/../../etc/passwd", headers=h1).status_code in (400, 404)
    assert c.put("/v1/files/%2e%2e/evil", headers=h1, content=b"x").status_code in (400, 404)
    jid = c.post("/v1/jobs", headers=h1, json={"command": "true"}).json()["id"]
    c.post("/api/admin/leases/1/end"); g2, h2 = approved(c, "Bob Roy")
    assert c.get(f"/v1/jobs/{jid}", headers=h2).status_code == 404                              # other lease's job
    assert c.get("/api/guest/unknown").status_code == 404
    anon = TestClient(A.app)
    for path in ("/api/admin/board",):
        assert anon.get(path).status_code == 401
    assert anon.post("/api/admin/requests/1/approve", json={}).status_code == 401
    for _ in range(5): assert anon.post("/api/admin/login", json={"password": "bad"}).status_code == 401
    assert anon.post("/api/admin/login", json={"password": "pw"}).status_code == 429             # locked out even with the right one

def test_validation(c):
    bad = dict(name="A", email="nope", purpose="x y z", hours=1)
    assert c.post("/api/requests", json=bad).status_code == 400
    assert c.post("/api/requests", json=dict(bad, email="a@b.co", hours=99)).status_code == 400


# ---------------- hardening round: claim, scheduling, admin tools, limits, recovery ----------------
def board(c): return c.get("/api/admin/board").json()
def lease_of(c, name): return next(l for l in board(c)["leases"] if l["name"] == name)
def pending_approve(c, name, hours=1, preferred=None):
    r = c.post("/api/requests", json=dict(name=name, email=f"{name.split()[0].lower()}@x.com", purpose="train a model", hours=hours, preferred_start=preferred))
    c.post(f"/api/admin/requests/{board(c)['pending'][-1]['id']}/approve", json={}); return r.json()["gtoken"]

def test_unclaimed_slot_waits_then_expires_and_never_blocks_others(c):
    pending_approve(c, "Ghost Guest")
    A.tick(); assert lease_of(c, "Ghost Guest")["state"] == "QUEUED"                        # nobody opened the page: GPU stays free
    g2, h2 = approved(c, "Real Person")                                                      # a present guest is not held up
    assert state(c, g2) == "ACTIVE"
    jump(A.S("claim_minutes") * 60 + 5)
    assert lease_of(c, "Ghost Guest")["ended_reason"] == "unclaimed"
    assert any("expired" in m[2] for m in A.MAILS)

def test_opening_the_page_claims_and_starts_the_slot(c):
    g = pending_approve(c, "Late Comer"); A.tick()
    assert lease_of(c, "Late Comer")["state"] == "QUEUED"
    c.get(f"/api/guest/{g}"); A.tick(); assert lease_of(c, "Late Comer")["state"] == "ACTIVE"

def test_time_spent_waiting_for_the_gpu_is_not_charged(c):
    g1, h1 = approved(c, "Ann Rao"); g2, h2 = approved(c, "Bob Roy")
    jump(3601 + 1200)                                                                        # Ann ends; Bob starts 20 min late (tick lag)
    assert state(c, g2) == "ACTIVE"
    assert c.get(f"/api/guest/{g2}").json()["lease"]["seconds_left"] >= 3590                  # full hour, not 40 minutes

def test_a_short_request_fills_a_gap_instead_of_queueing_at_the_tail(c):
    far = A.now() + 10 * 3600
    c.get(f"/api/guest/{pending_approve(c, 'Far Future', 1, far)}")                           # claimed, so it reserves its window
    pending_approve(c, "Fits Before", 1)
    assert lease_of(c, "Fits Before")["start"] < far and lease_of(c, "Far Future")["start"] == far

def test_admin_can_reissue_a_lost_key(c):
    g, old = approved(c)
    assert c.post("/api/admin/leases/1/reissue-key").status_code == 200
    assert c.get("/v1/lease", headers=old).json()["detail"]["error"] == "invalid_key"       # old key is dead at once
    new = {"Authorization": "Bearer " + c.post(f"/api/guest/{g}/reveal-key").json()["key"]}
    assert c.get("/v1/lease", headers=new).json()["state"] == "ACTIVE"

def test_admin_can_add_and_remove_time(c):
    g, h = approved(c)
    before = c.get("/v1/lease", headers=h).json()["seconds_left"]
    assert c.post("/api/admin/leases/1/adjust", json={"minutes": 30}).status_code == 200
    assert c.get("/v1/lease", headers=h).json()["seconds_left"] >= before + 1790
    assert c.post("/api/admin/leases/1/adjust", json={"minutes": -600}).status_code == 400   # cannot cut below now

def test_blocking_an_email_stops_current_and_future_requests(c):
    g, h = approved(c, "Bad Actor"); email = "bad@x.com"
    assert c.post("/api/admin/block", json={"email": email}).status_code == 200
    assert c.get("/v1/lease", headers=h).json()["state"] == "ENDED"
    r = c.post("/api/requests", json=dict(name="Bad Actor", email=email, purpose="again please", hours=1)); assert r.status_code == 403
    c.post("/api/admin/unblock", json={"email": email})
    assert c.post("/api/requests", json=dict(name="Bad Actor", email=email, purpose="again please", hours=1)).status_code == 201

def test_settings_change_takes_effect_and_is_validated(c):
    assert c.post("/api/admin/settings", json={"values": {"max_hours": 2}}).status_code == 200
    assert c.post("/api/requests", json=dict(name="Big Ask", email="b@x.com", purpose="long run", hours=3)).status_code == 400
    assert c.post("/api/admin/settings", json={"values": {"max_hours": 9999}}).status_code == 400
    assert c.post("/api/admin/settings", json={"values": {"nope": 1}}).status_code == 400
    assert c.get("/api/status").json()["max_hours"] == 2

def test_spam_controls(c):
    assert c.post("/api/requests", json=dict(name="Bot", email="bot@x.com", purpose="buy pills", hours=1, website="http://spam")).status_code == 201
    assert board(c)["pending"] == []                                                         # honeypot: accepted, stored nowhere
    codes = [c.post("/api/requests", json=dict(name=f"P{i}", email=f"p{i}@x.com", purpose="train model", hours=1)).status_code for i in range(7)]
    assert codes[:5] == [201] * 5 and codes[5:] == [429, 429]                                # per-network cap
    A.HITS.clear(); c.post("/api/admin/settings", json={"values": {"max_pending": 5}})
    assert c.post("/api/requests", json=dict(name="Q", email="q@x.com", purpose="train model", hours=1)).status_code == 503

def test_hashed_password_totp_and_global_throttle(c, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_PASSWORD", ""); monkeypatch.setattr(A, "ADMIN_PASSWORD_HASH", A.hash_password("s3cret-pass"))
    anon = TestClient(A.app)
    assert anon.post("/api/admin/login", json={"password": "pw"}).status_code == 401           # old plain password no longer works
    assert anon.post("/api/admin/login", json={"password": "s3cret-pass"}).status_code == 200
    secret = "JBSWY3DPEHPK3PXP"; monkeypatch.setattr(A, "ADMIN_TOTP", secret); A.FAILS.clear()
    assert anon.get("/api/admin/login-info").json() == {"totp": True}
    assert anon.post("/api/admin/login", json={"password": "s3cret-pass"}).status_code == 401  # password alone is not enough
    assert anon.post("/api/admin/login", json={"password": "s3cret-pass", "code": A.totp(secret, A.now())}).status_code == 200
    assert A.totp("JBSWY3DPEHPK3PXP", 59) == "996554"                                          # RFC 6238-style known answer for this secret
    A.FAILS["*"] = [time.time()] * 20                                                         # spread-out guessing from "many" IPs
    assert anon.post("/api/admin/login", json={"password": "s3cret-pass", "code": A.totp(secret, A.now())}).status_code == 429

def test_a_job_that_ignores_sigterm_is_killed_by_the_database_driven_escalation(c):
    g, h = approved(c)
    c.post("/v1/jobs", headers=h, json={"command": "trap '' TERM; echo $$ > pid.txt; sleep 60"})
    for _ in range(50):                                                                        # wait for the job to publish its own pid
        r = c.get("/v1/files/pid.txt", headers=h)
        if r.status_code == 200 and r.content.strip(): break
        time.sleep(0.1)
    pid = int(r.content)
    c.post(f"/api/guest/{g}/answer", json={"answer": "leave"}); time.sleep(0.3)
    os.kill(pid, 0)                                                                            # TERM was ignored: still alive
    jump(2)                                                                                    # past kill_at; no in-memory timer exists
    time.sleep(0.3); A.tick()
    with pytest.raises(ProcessLookupError): os.kill(pid, 0)

def test_uploads_are_streamed_capped_and_cannot_follow_symlinks_out(c):
    g, h = approved(c)
    assert c.put("/v1/files/big.bin", headers=h, content=b"x" * 2000).status_code == 413
    assert c.put("/v1/files/sub/dir/ok.txt", headers=h, content=b"y" * 900).json()["bytes"] == 900
    assert c.get("/v1/files/sub/dir/ok.txt", headers=h).content == b"y" * 900
    jid = c.post("/v1/jobs", headers=h, json={"command": "ln -s /etc/hosts link"}).json()["id"]; wait_job(c, h, jid)
    assert c.get("/v1/files/link", headers=h).status_code == 400
    assert c.get("/v1/files/missing.txt", headers=h).status_code == 404

def test_watchdog_stops_runaway_log_output_and_disk_use(c):
    g, h = approved(c)
    j1 = c.post("/v1/jobs", headers=h, json={"command": "head -c 5000 /dev/zero | tr '\\0' a; sleep 60"}).json()["id"]
    time.sleep(0.5); A.watchdog()
    assert wait_job(c, h, j1, ("KILLED",))["state"] == "KILLED" and any(e["kind"] == "limit" for e in c.get("/v1/events", headers=h).json())
    A.OFFSET[0] += 0; A.MAX_LOG_MB = 1000                                                      # now only the disk guard can trip
    j2 = c.post("/v1/jobs", headers=h, json={"command": "head -c 20000 /dev/zero > blob.bin; sleep 60"}).json()["id"]
    time.sleep(0.5); A._wd = 0; A.watchdog()
    assert wait_job(c, h, j2, ("KILLED",))["state"] == "KILLED"
    A.MAX_LOG_MB = 0.0005

def test_notifications_go_to_the_guest_with_their_private_link(c):
    g, h = approved(c); c.post("/v1/jobs", headers=h, json={"command": "sleep 60"}); jump(3601)
    subjects = " | ".join(m[1] for m in A.MAILS)
    assert "approved" in subjects and "slot has started" in subjects and "Time is up" in subjects
    assert all(f"/#/g/{g}" in m[2] for m in A.MAILS if m[0] == "ann@x.com")

def test_database_is_backed_up_and_restored_on_a_fresh_container(c, tmp_path, monkeypatch):
    monkeypatch.setattr(A, "BACKUP_DIR", str(tmp_path / "bk")); guest(c, "Keep Me")
    A._bk[0] = 0; A.backup(); path = str(tmp_path / "t.db")
    A.db.close()
    for f in tmp_path.glob("t.db*"): f.unlink()                                               # container recreated: DB is gone
    A.connect(path)
    assert A.q1("select count(*) c from requests where name='Keep Me'")["c"] == 1

def test_old_database_is_migrated_in_place_without_losing_leases(tmp_path):
    old = sqlite3.connect(tmp_path / "old.db")
    old.executescript("""create table requests(id integer primary key, name text, email text, purpose text, hours real, preferred_start integer, status text, gtoken text unique, deny_reason text, created integer);
      create table leases(id integer primary key, request_id integer, start integer, end integer, state text, key_hash text unique, key_reveal text, extensions integer default 0, os_user text, workdir text, grace_until integer, ext_pending integer default 0, warned integer default 0, ended_reason text, ended_at integer, cleaned integer default 0);
      create table jobs(id integer primary key, lease_id integer, command text, pid integer, state text, exit_code integer, started integer, ended integer);
      insert into requests(id,name,email,status,gtoken) values(1,'Old','o@x.com','APPROVED','tok');
      insert into leases(id,request_id,start,end,state,key_hash) values(1,1,0,99999999999,'ACTIVE','h');""")
    old.commit(); old.close()
    A.connect(str(tmp_path / "old.db"))
    L = A.q1("select * from leases where id=1")
    assert L["state"] == "ACTIVE" and L["claimed"] == 1 and "kill_at" in [r["name"] for r in A.q("pragma table_info(jobs)")]
    A.connect(str(tmp_path / "old.db"))                                                       # idempotent on second start

@pytest.mark.skipif(not (A.ISOLATE and hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs root + GS_ISOLATE=1 (run on the server)")
def test_on_server_jobs_run_as_a_limited_lease_user_and_orphans_are_swept(c):
    g, h = approved(c)
    jid = c.post("/v1/jobs", headers=h, json={"command": "id -u; ulimit -u; ulimit -f; (setsid sleep 300 >/dev/null 2>&1 &); sleep 1"}).json()["id"]
    j = wait_job(c, h, jid); out = c.get(f"/v1/jobs/{jid}/logs", headers=h).json()["text"].split()
    assert j["state"] == "SUCCEEDED" and int(out[0]) != 0 and out[1] == str(A.MAX_PROCS)
    c.post(f"/api/guest/{g}/end"); jump(A.KILL_GRACE + 5); A._wd = 0; A.watchdog()
    left = subprocess.run(["pgrep", "-u", A.USER_PREFIX + "1"], capture_output=True, text=True).stdout.split(); assert left == []


def test_a_job_that_outlives_a_server_restart_keeps_its_real_exit_code(c):
    g, h = approved(c)
    ok = c.post("/v1/jobs", headers=h, json={"command": "exit 0"}).json()["id"]; bad = c.post("/v1/jobs", headers=h, json={"command": "exit 7"}).json()["id"]
    lost = c.post("/v1/jobs", headers=h, json={"command": "true"}).json()["id"]
    for j in (ok, bad, lost): A.PROCS.pop(j).wait()                                            # "restart": handles gone, processes already over
    os.remove(os.path.join(A.q1("select workdir from leases where id=1")["workdir"], f".job-{lost}.exit"))
    A.tick()
    got = {j: (A.q1("select state, exit_code from jobs where id=?", j)) for j in (ok, bad, lost)}
    assert got[ok] == {"state": "SUCCEEDED", "exit_code": 0} and got[bad] == {"state": "FAILED", "exit_code": 7}
    assert got[lost] == {"state": "FINISHED", "exit_code": None}                              # unknown is reported as unknown, not as failure


# ---------- v2.1 features ----------
def test_versioned_migrations_leave_a_live_shaped_database_alone(tmp_path):
    """The deployed DB has every earlier in-place column but user_version 0. It must upgrade without re-running old data fixes."""
    p = tmp_path / "live.db"; d = sqlite3.connect(p)
    d.executescript("""create table requests(id integer primary key, name text, email text, purpose text, hours real, preferred_start integer, status text, gtoken text unique, deny_reason text, created integer);
      create table leases(id integer primary key, request_id integer, start integer, end integer, state text, key_hash text unique, key_reveal text, extensions integer default 0, os_user text, workdir text, grace_until integer, ext_pending integer default 0, warned integer default 0, ended_reason text, ended_at integer, cleaned integer default 0, claimed integer default 0, approved_at integer, seen_at integer);
      create table jobs(id integer primary key, lease_id integer, command text, pid integer, state text, exit_code integer, started integer, ended integer, kill_at integer);
      create table events(id integer primary key, lease_id integer, ts integer, kind text, msg text);
      create table audit(id integer primary key, ts integer, actor text, action text, detail text);
      insert into requests(id,name,email,status,gtoken) values(1,'Wait','w@x.com','APPROVED','tok');
      insert into leases(id,request_id,start,end,state,key_hash,claimed) values(1,1,0,99999999999,'QUEUED','h',0);
      insert into audit(ts,actor,action,detail) values(1,'admin','old','legacy row without a hash');""")
    d.commit(); d.close()
    A.connect(str(p))
    assert A.db.execute("pragma user_version").fetchone()[0] == len(A.MIGRATIONS)
    assert A.q1("select claimed from leases where id=1")["claimed"] == 0                  # not forced to 1 again
    assert {"env"} <= {r["name"] for r in A.q("pragma table_info(jobs)")} and A.q("select * from conns") == []
    A.audit("test", "new"); assert A.verify_audit() is None                                # legacy rows have no hash and are skipped
    A.connect(str(p)); assert A.db.execute("pragma user_version").fetchone()[0] == len(A.MIGRATIONS)   # runs once

def test_jobs_submitted_before_the_slot_starts_run_when_it_does(c):
    g1, h1 = approved(c, "Ann Rao"); g2, h2 = approved(c, "Bob Roy")
    r = c.post("/v1/jobs", headers=h2, json={"command": "echo hi > out.txt"})
    assert r.status_code == 201 and r.json()["state"] == "QUEUED"
    assert c.get("/v1/jobs", headers=h2).json()[0]["state"] == "QUEUED"
    assert c.get("/v1/lease", headers=h2).status_code == 403                                  # lease info still says "not yet"
    assert c.put("/v1/files/x", headers=h2, content=b"1").status_code == 403                  # no workspace before the slot starts
    jump(3601)                                                                                # Ann's slot ends, Bob's starts and his job launches in the same tick
    assert wait_job(c, h2, r.json()["id"])["state"] == "SUCCEEDED"
    assert c.get("/v1/files/out.txt", headers=h2).text.strip() == "hi"

def test_queued_jobs_can_be_cancelled_are_capped_and_die_with_their_lease(c):
    g1, h1 = approved(c); g2, h2 = approved(c, "Bob Roy")
    ids = [c.post("/v1/jobs", headers=h2, json={"command": "sleep 5"}).json()["id"] for _ in range(A.MAX_QUEUED_JOBS)]
    assert c.post("/v1/jobs", headers=h2, json={"command": "true"}).json()["detail"]["error"] == "too_many_jobs"
    assert c.post(f"/v1/jobs/{ids[0]}/kill", headers=h2).status_code == 200
    assert c.get(f"/v1/jobs/{ids[0]}", headers=h2).json()["state"] == "CANCELLED"
    c.post(f"/api/guest/{g2}/cancel"); A.tick()                                               # the guest gives up the slot before it starts
    assert c.get(f"/v1/jobs/{ids[1]}", headers=h2).json()["state"] == "CANCELLED"

def test_pause_switch_blocks_new_and_queued_jobs_and_shows_a_banner(c):
    g1, h1 = approved(c, "Ann Rao"); g2, h2 = approved(c, "Bob Roy")
    qid = c.post("/v1/jobs", headers=h2, json={"command": "true"}).json()["id"]
    assert c.post("/api/admin/notice", json={"frozen": True, "banner": "Maintenance at 6"}).status_code == 200
    r = c.post("/v1/jobs", headers=h1, json={"command": "true"}); assert r.status_code == 403 and r.json()["detail"]["error"] == "frozen"
    s = c.get("/api/status").json(); assert s["frozen"] is True and s["banner"] == "Maintenance at 6"
    assert c.get(f"/api/guest/{g2}").json()["banner"] == "Maintenance at 6" and c.get("/api/admin/board").json()["frozen"] is True
    jump(3601); assert state(c, g2) == "ACTIVE" and c.get(f"/v1/jobs/{qid}", headers=h2).json()["state"] == "QUEUED"   # their slot runs, the job waits
    c.post("/api/admin/notice", json={"frozen": False, "banner": ""}); A.tick()
    assert wait_job(c, h2, qid)["state"] == "SUCCEEDED" and c.get("/api/status").json()["banner"] == ""

def test_event_stream_replays_and_ends_with_the_lease(c):
    g, h = approved(c); c.post(f"/api/guest/{g}/end")
    body = c.get("/v1/stream", headers=h).text
    assert "event: started" in body and "event: ended" in body and body.count("\nid: ") + body.startswith("id: ") >= 2
    assert c.get("/v1/stream?since=99999", headers=h).text == ""                              # nothing newer and the lease is over: closes at once
    assert c.get("/v1/stream").status_code == 401

def test_job_finished_events_reach_the_agent(c):
    g, h = approved(c); jid = c.post("/v1/jobs", headers=h, json={"command": "exit 3"}).json()["id"]; wait_job(c, h, jid)
    ev = [e for e in c.get("/v1/events", headers=h).json() if e["kind"] == "job_finished"]
    assert ev and f"Job {jid} failed (exit 3)" in ev[0]["msg"]

def test_outputs_download_as_one_archive_for_agent_and_guest(c):
    g, h = approved(c); wait_job(c, h, c.post("/v1/jobs", headers=h, json={"command": "mkdir -p sub && echo a > sub/a.txt"}).json()["id"])
    for url, hd in (("/v1/archive", h), (f"/api/guest/{g}/archive", {})):
        r = c.get(url, headers=hd); assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        assert any(n.endswith("sub/a.txt") for n in tarfile.open(fileobj=io.BytesIO(r.content)).getnames())
    assert c.get(f"/api/guest/{guest(c, 'Dan Roy')}/archive").status_code == 404                # no lease, nothing to download

def test_calendar_file_carries_the_slot_times(c):
    g, h = approved(c); L = A.q1("select * from leases where id=1")
    r = c.get(f"/api/guest/{g}/calendar.ics"); assert r.headers["content-type"].startswith("text/calendar")
    assert "BEGIN:VEVENT" in r.text and time.strftime("DTSTART:%Y%m%dT%H%M%SZ", time.gmtime(L["start"])) in r.text and f"#/g/{g}" in r.text
    assert c.get(f"/api/guest/{guest(c, 'Dan Roy')}/calendar.ics").status_code == 404

def test_acceptable_use_box(c):
    base = dict(name="Ann Rao", email="a@x.com", purpose="train a model", hours=1)
    assert c.post("/api/requests", json={**base, "agree": False}).status_code == 400
    assert c.post("/api/requests", json={**base, "agree": True}).status_code == 201 and A.q1("select aup_at from requests order by id desc limit 1")["aup_at"]
    assert c.post("/api/requests", json=base).status_code == 201                              # an older page with no box still works...
    assert A.q1("select aup_at from requests order by id desc limit 1")["aup_at"] is None     # ...but is not stamped

def test_audit_log_detects_edits(c):
    approved(c); c.post("/api/admin/leases/1/adjust", json={"minutes": 10})
    assert c.get("/api/admin/audit/verify").json()["ok"]
    rows = A.q("select id from audit order by id"); assert len(rows) >= 3
    A.ex("update audit set detail='edited' where id=?", rows[1]["id"])
    v = c.get("/api/admin/audit/verify").json(); assert v["ok"] is False and v["first_bad_id"] == rows[1]["id"]

def test_audit_log_detects_deleted_rows(c):
    approved(c); c.post("/api/admin/leases/1/adjust", json={"minutes": 10})
    rows = A.q("select id from audit order by id"); A.ex("delete from audit where id=?", rows[1]["id"])
    assert c.get("/api/admin/audit/verify").json()["ok"] is False

def test_health_and_metrics(c, monkeypatch):
    assert c.get("/healthz").json()["ok"] is True
    approved(c); anon = TestClient(A.app)
    assert anon.get("/metrics").status_code == 401
    assert 'gpuslot_leases{state="ACTIVE"} 1' in c.get("/metrics").text
    monkeypatch.setattr(A, "METRICS_TOKEN", "tok")
    assert anon.get("/metrics", headers={"Authorization": "Bearer tok"}).status_code == 200 and anon.get("/metrics", headers={"Authorization": "Bearer x"}).status_code == 401
    monkeypatch.setenv("GS_TICK", "1"); saved = A.LAST_TICK[0]; A.LAST_TICK[0] = time.time() - 100       # the lease timer thread has stopped
    try: assert c.get("/healthz").status_code == 503
    finally: A.LAST_TICK[0] = saved

def test_security_headers_and_cache_rules(c):
    r = c.get("/"); csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-cache"
    assert c.get("/api/status").headers["cache-control"] == "no-store"

def test_per_key_rate_limit(c, monkeypatch):
    g, h = approved(c); monkeypatch.setattr(A, "KEY_RATE", 3)
    assert [c.get("/v1/jobs", headers=h).status_code for _ in range(5)] == [200, 200, 200, 429, 429]

def tcp_line(ip, port, uid, st="01"):
    p = ipaddress.ip_address(ip).packed; h = "".join(p[i:i + 4][::-1].hex() for i in range(0, len(p), 4)).upper()
    return f"   0: 0100007F:C350 {h}:{port:04X} {st} 00000000:00000000 00:00000000 00000000  {uid}        0 1 1 0 0"
HEAD = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode"

def test_network_scan_logs_destinations_and_flags_pool_ports(c):
    approved(c)
    t4 = "\n".join([HEAD, tcp_line("93.184.216.34", 443, 1002), tcp_line("45.9.148.10", 3333, 1002), tcp_line("10.0.0.5", 3333, 1002),
                    tcp_line("45.9.148.11", 3333, 999), tcp_line("127.0.0.1", 4444, 1002), tcp_line("45.9.148.13", 3333, 1002, st="06")])
    assert A.scan_conns(1, 1002, t4, HEAD) == [("45.9.148.10", 3333)]                        # public + pool port + this user + live socket only
    assert A.scan_conns(1, 1002, t4, HEAD) == []                                              # reported once
    t6 = "\n".join([HEAD, tcp_line("::ffff:45.9.148.12", 3333, 1002), tcp_line("2606:4700:4700::1111", 443, 1002)])
    assert A.scan_conns(1, 1002, HEAD, t6) == [("45.9.148.12", 3333)]                          # IPv4-mapped IPv6 is unwrapped; plain IPv6 is logged, not flagged
    assert [(r["ip"], r["flagged"]) for r in A.q("select ip, flagged from conns order by ip")] == [("2606:4700:4700::1111", 0), ("45.9.148.10", 1), ("45.9.148.12", 1), ("93.184.216.34", 0)]

def test_miner_names():
    assert all(A.is_miner(n) for n in ("xmrig", "XMRig", "t-rex", "lolMiner", "nbminer")) and not any(A.is_miner(n) for n in ("python3", "bash", "sleep", "torchrun"))

def test_admin_gets_a_push_for_requests_and_waiting_extensions(c, monkeypatch):
    sent = []; monkeypatch.setattr(A, "PUSH_URL", "https://ntfy.example/x"); monkeypatch.setattr(A, "PUSH", lambda t, b: sent.append((t, b)))
    guest(c, "Cara Lee"); assert "Cara Lee" in sent[0][0]
    g1, h1 = approved(c, "Ann Rao"); approved(c, "Bob Roy")
    assert c.post(f"/api/guest/{g1}/answer", json={"answer": "extend"}).json()["result"] == "pending_admin"
    assert any("extension waiting" in t for t, _ in sent)

@pytest.mark.skipif(not (A.ISOLATE and hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs root + GS_ISOLATE=1 (run on the server)")
def test_on_server_a_miner_process_is_killed_and_flagged(c):
    g, h = approved(c)
    jid = c.post("/v1/jobs", headers=h, json={"command": "cp /bin/sleep ./xmrig && (setsid ./xmrig 300 >/dev/null 2>&1 &); sleep 1"}).json()["id"]; wait_job(c, h, jid)
    A._wd = 0; A.watchdog(); time.sleep(0.3)
    assert subprocess.run(["pgrep", "-u", A.USER_PREFIX + "1"], capture_output=True, text=True).stdout.split() == []
    assert any(e["kind"] == "suspicious" for e in c.get("/v1/events", headers=h).json())


def test_queue_shows_realistic_start_times_not_overlapping_ones(c):
    g1, h1 = approved(c, "Ann Rao"); g2, h2 = approved(c, "Bob Roy"); g3, h3 = approved(c, "Cyd Lee")
    cur = c.get("/api/status").json(); q = cur["queue"]
    assert q[0]["start"] == cur["current"]["ends"] and q[1]["start"] == q[0]["end"]               # back to back, never overlapping
    assert c.get(f"/api/guest/{g3}").json()["lease"]["start"] == q[1]["start"]
    assert f"DTSTART:{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(q[1]['start']))}" in c.get(f"/api/guest/{g3}/calendar.ics").text


# ---------- SDK, CLI, MCP: against a real HTTP server, not mocks ----------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sdk"))
import gpuslot as G

@pytest.fixture
def live(c):
    import uvicorn
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(A.app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))   # lifespan off: keep the test database
    stop = threading.Event(); threading.Thread(target=srv.run, daemon=True).start()
    def ticker():
        while not stop.wait(0.1): A.tick()                    # the real server does this in its own thread
    threading.Thread(target=ticker, daemon=True).start()
    while not srv.started: time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    stop.set(); srv.should_exit = True; time.sleep(0.3)

def test_sdk_runs_streams_logs_moves_files_and_reports_errors(c, live):
    g, h = approved(c); s = G.GPUSlot(live, h["Authorization"][7:])
    assert s.lease()["state"] == "ACTIVE"
    jid = s.run("echo hello; echo oops >&2")
    assert "".join(s.tail(jid, poll=0.1)).split() == ["hello", "oops"] and s.wait(jid, poll=0.1)["state"] == "SUCCEEDED"
    assert s.put("in/my data.txt", b"abc") == 3 and s.get("in/my data.txt") == b"abc"                # spaces in paths are quoted
    with pytest.raises(G.Error) as e: s.get("nope.txt")
    assert e.value.status == 404 and e.value.code == "not_found"
    assert any(n.endswith("data.txt") for n in tarfile.open(fileobj=io.BytesIO(s.archive())).getnames()) and s.events() and s.jobs()
    with pytest.raises(G.Error) as e: G.GPUSlot(live, "gs_nope").lease()
    assert e.value.code == "invalid_key"
    with pytest.raises(TimeoutError): s.wait(s.run("sleep 30"), poll=0.1, timeout=0.5)

def cli(live, key, *args):
    return subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "sdk", "gpuslot.py"), *args], capture_output=True, text=True,
                          env={**os.environ, "GPUSLOT_URL": live, "GPUSLOT_KEY": key}, timeout=60)

def test_cli_run_wait_streams_output_and_returns_the_jobs_exit_code(c, live):
    g, h = approved(c); key = h["Authorization"][7:]
    ok = cli(live, key, "run", "echo from-the-gpu", "--wait"); assert ok.returncode == 0 and "from-the-gpu" in ok.stdout
    bad = cli(live, key, "run", "echo boom; exit 3", "--wait"); assert bad.returncode == 3 and "boom" in bad.stdout
    env = cli(live, key, "run", "echo $GREETING", "-e", "GREETING=hej", "--wait"); assert "hej" in env.stdout
    assert json.loads(cli(live, key, "lease").stdout)["state"] == "ACTIVE"
    assert cli(live, "gs_wrong", "lease").returncode != 0 and "invalid_key" in cli(live, "gs_wrong", "lease").stderr

def test_mcp_server_speaks_json_rpc_over_stdio(c, live):
    g, h = approved(c)
    p = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "..", "sdk", "gpuslot.py"), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "GPUSLOT_URL": live, "GPUSLOT_KEY": h["Authorization"][7:]})
    def rpc(i, method, **params):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"); p.stdin.flush(); return json.loads(p.stdout.readline())
    try:
        assert rpc(1, "initialize", protocolVersion="2025-03-26")["result"]["serverInfo"]["name"] == "gpuslot"
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"); p.stdin.flush()      # a notification: no reply expected
        names = {t["name"] for t in rpc(2, "tools/list")["result"]["tools"]}; assert {"gpuslot_run", "gpuslot_logs", "gpuslot_lease", "gpuslot_write_file"} <= names
        run = rpc(3, "tools/call", name="gpuslot_run", arguments={"command": "echo via-mcp"})["result"]; assert not run["isError"]
        jid = json.loads(run["content"][0]["text"])["job"]; wait_job(c, h, jid)
        assert "via-mcp" in rpc(4, "tools/call", name="gpuslot_logs", arguments={"job": jid})["result"]["content"][0]["text"]
        assert rpc(5, "tools/call", name="gpuslot_write_file", arguments={"path": "a.txt", "content": "hi"})["result"]["isError"] is False
        assert rpc(6, "tools/call", name="gpuslot_read_file", arguments={"path": "a.txt"})["result"]["content"][0]["text"] == "hi"
        bad = rpc(7, "tools/call", name="gpuslot_read_file", arguments={"path": "missing"})["result"]; assert bad["isError"] and "not_found" in bad["content"][0]["text"]
        assert rpc(8, "tools/call", name="gpuslot_job", arguments={})["result"]["isError"]                           # missing argument is an error result, not a crash
        assert rpc(9, "no/such")["error"]["code"] == -32601
    finally: p.kill(); p.wait()
