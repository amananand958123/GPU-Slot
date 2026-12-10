import os, time
os.environ.update(GS_ADMIN_PASSWORD="pw", GS_KILL_GRACE="1", GS_TICK="0", GS_WORK="/tmp/gs-test-work")
import pytest
from fastapi.testclient import TestClient
import app as A

@pytest.fixture
def c(tmp_path):
    A.connect(str(tmp_path / "t.db")); A.OFFSET[0] = 0; A.PROCS.clear(); A._gpu[0] = 0; A.FAILS.clear()
    cl = TestClient(A.app)
    assert cl.post("/api/admin/login", json={"password": "pw"}).status_code == 200
    return cl

def guest(c, name="Ann Rao", hours=1):
    return c.post("/api/requests", json=dict(name=name, email=f"{name[:3].lower()}@x.com", purpose="train a model", hours=hours)).json()["gtoken"]

def approved(c, name="Ann Rao", hours=1):
    g = guest(c, name, hours)
    rid = c.get("/api/admin/board").json()["pending"][-1]["id"]
    assert c.post(f"/api/admin/requests/{rid}/approve", json={}).status_code == 200
    key = c.post(f"/api/guest/{g}/reveal-key").json()["key"]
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
    jump(A.GRACE + 1); assert state(c, g1) == "ENDED"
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
