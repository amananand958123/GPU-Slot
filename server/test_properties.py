"""Property-based tests: random sequences of approvals, claims, jobs, extensions, leaves and clock jumps must never break the scheduler's promises."""
import shutil, tempfile
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule
import app as A

def has(sql): return lambda self: bool(A.q(sql))          # a rule is only offered when it can act, so the random walk spends its steps on interesting states

class Scheduler(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.tmp = tempfile.mkdtemp(); A.connect(self.tmp + "/t.db"); A.OFFSET[0] = 0; A.PROCS.clear(); A.HITS.clear()
        self.live, self.pid, self.n = set(), 10_000_000, 0
        self.saved = (A.alive, A._killpg, A.launch, A.ISOLATE, A.NOTIFY)
        A.alive = lambda pid: pid in self.live                                 # no real processes: a "job" is a pid in this set
        A._killpg = lambda pid, sig: self.live.discard(pid)
        A.ISOLATE, A.NOTIFY = False, lambda *a: None
        def fake_launch(L, jid, command, env): self.pid += 1; self.live.add(self.pid); A.ex("update jobs set pid=? where id=?", self.pid, jid)
        A.launch = fake_launch

    def teardown(self):
        A.alive, A._killpg, A.launch, A.ISOLATE, A.NOTIFY = self.saved; shutil.rmtree(self.tmp, ignore_errors=True)

    @rule(hours=st.floats(0.25, 6), later=st.integers(0, 10), claimed=st.booleans())
    def approve(self, hours, later, claimed):
        self.n += 1
        rid = A.ex("insert into requests(name,email,purpose,hours,status,gtoken,created) values(?,?,?,?,?,?,?)", f"g{self.n}", f"g{self.n}@x.com", "p", hours, "PENDING", f"t{self.n}", A.now())
        lid = A.make_lease(A.q1("select * from requests where id=?", rid), hours, A.next_start(A.now() + later * 600 if later else None, hours))
        if claimed: A.ex("update leases set claimed=1, seen_at=? where id=?", A.now(), lid)
        A.tick()

    @rule(secs=st.one_of(st.integers(1, 1200), st.sampled_from([59, 60, 599, 600, 601, 3599, 3600, 3601])))   # include the boundaries: grace (600 s), slot (3600 s)
    def time_passes(self, secs): A.OFFSET[0] += secs; A.tick()

    @precondition(has("select 1 from leases where state='QUEUED' and claimed=0"))
    @rule()
    def guest_opens_their_page_later(self):
        for L in A.q("select * from leases where state='QUEUED' and claimed=0 limit 1"): A.ex("update leases set claimed=1, seen_at=? where id=?", A.now(), L["id"])
        A.tick()

    @precondition(has("select 1 from leases where state='ACTIVE'"))
    @rule()
    def agent_starts_a_job(self):
        for L in A.q("select * from leases where state='ACTIVE'"):
            try: A.start_job(L, "x", {})
            except A.HTTPException: pass                                       # too many at once
        A.tick()

    @precondition(has("select 1 from leases where state='QUEUED' and claimed=1"))
    @rule()
    def agent_queues_a_job_early(self):
        for L in A.q("select * from leases where state='QUEUED' and claimed=1 limit 1"):
            try: A.queue_job(L, "x", {})
            except A.HTTPException: pass
        A.tick()

    @precondition(has("select 1 from leases where state='ACTIVE'"))
    @rule()
    def the_slot_runs_out_with_a_job_still_going(self):
        """The case the product exists for: time is up, a job runs, and someone is waiting."""
        for L in A.q("select * from leases where state='ACTIVE'"):
            try: A.start_job(L, "x", {})
            except A.HTTPException: pass
            A.OFFSET[0] += max(0, L["end"] - A.now()) + 1
        A.tick()

    @precondition(has("select 1 from leases where state='GRACE'"))
    @rule()
    def the_job_finishes_during_grace(self):
        for L in A.q("select * from leases where state='GRACE'"):
            for J in A.running(L["id"]): self.live.discard(J["pid"])
        A.tick()

    @precondition(lambda self: bool(self.live))
    @rule()
    def a_job_exits(self):
        if self.live: self.live.pop()
        A.tick()

    @precondition(has("select 1 from leases where state in ('ACTIVE','GRACE')"))
    @rule()
    def guest_leaves(self):
        for L in A.busy(): A.end_lease(L, "left")
        A.tick()

    @precondition(has("select 1 from leases where state in ('ACTIVE','GRACE')"))
    @rule()
    def guest_asks_for_more_time(self):
        for L in A.busy(): A.request_extension(L)
        A.tick()

    @precondition(has("select 1 from leases where ext_pending=1"))
    @rule()
    def admin_approves_extension(self):
        for L in A.q("select * from leases where ext_pending=1"): A.grant_extension(L)
        A.tick()

    @precondition(has("select 1 from leases where state='QUEUED'"))
    @rule()
    def guest_cancels_before_start(self):
        for L in A.q("select * from leases where state='QUEUED' limit 1"): A.ex("update leases set state='REVOKED', ended_reason='cancelled', ended_at=? where id=?", A.now(), L["id"])
        A.tick()

    @invariant()
    def one_holder_at_a_time(self): assert len(A.busy()) <= 1

    @invariant()
    def jobs_only_run_inside_their_lease(self):
        assert A.q1("select count(*) c from jobs j join leases l on l.id=j.lease_id where j.state='RUNNING' and l.state not in ('ACTIVE','GRACE')")["c"] == 0

    @invariant()
    def no_queued_job_outlives_its_lease(self):
        assert A.q1("select count(*) c from jobs j join leases l on l.id=j.lease_id where j.state='QUEUED' and l.state in ('ENDED','REVOKED')")["c"] == 0

    @invariant()
    def the_gpu_never_idles_while_a_present_guest_waits(self):
        if not A.busy(): assert not A.q("select 1 from leases where state='QUEUED' and claimed=1 and start<=?", A.now())

    @invariant()
    def only_present_guests_hold_the_gpu_and_never_before_their_start(self):
        for L in A.busy(): assert L["claimed"] == 1 and L["start"] <= A.now()

    @invariant()
    def time_is_enforced(self):
        assert not A.q("select 1 from leases where state='ACTIVE' and end<=?", A.now())                     # expired: grace or ended, never still active
        for L in A.q("select * from leases where state='GRACE'"): assert A.running(L["id"])                  # grace exists only for a running job
        assert not A.q("select 1 from leases where state='GRACE' and grace_until<=?", A.now())                  # silence never keeps the GPU

TestScheduler = Scheduler.TestCase
TestScheduler.settings = settings(max_examples=150, stateful_step_count=40, deadline=None, suppress_health_check=list(HealthCheck))

@settings(max_examples=200, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(st.tuples(st.integers(0, 60), st.integers(1, 12)), max_size=8), st.integers(0, 60), st.integers(1, 12))
def test_next_start_never_overlaps_a_reserved_slot(existing, wanted, hours):
    A.connect(":memory:"); A.OFFSET[0] = 0; base = A.now()
    for i, (s, d) in enumerate(existing):
        A.ex("insert into leases(request_id,start,end,state,claimed) values(?,?,?,?,1)", i, base + s * 3600, base + (s + d) * 3600, "QUEUED")
    t = A.next_start(base + wanted * 3600, hours)
    assert t >= base + wanted * 3600
    for s, d in existing: assert t + hours * 3600 <= base + s * 3600 or t >= base + (s + d) * 3600
