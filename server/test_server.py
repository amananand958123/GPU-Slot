import os, sqlite3, subprocess, time
os.environ.setdefault("GS_USER_PREFIX", "gt")      # never collide with live lease users (gs<N>) when run on the server
os.environ.update(GS_ADMIN_PASSWORD="pw", GS_KILL_GRACE="1", GS_TICK="0", GS_WORK="/tmp/gs-test-work", GS_WD_INTERVAL="0", GS_DISK_INTERVAL="0",
                  GS_MAX_UPLOAD="1000", GS_MAX_DISK_GB="0.000001", GS_MAX_LOG_MB="0.0005")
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
    g = pending_approve(c, "Ghost Guest")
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
