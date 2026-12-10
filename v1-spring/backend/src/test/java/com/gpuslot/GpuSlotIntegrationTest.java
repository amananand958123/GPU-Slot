package com.gpuslot;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.gpuslot.dto.Dto.*;
import com.gpuslot.entity.*;
import com.gpuslot.exception.Errors;
import com.gpuslot.repository.*;
import com.gpuslot.service.*;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.dao.DataIntegrityViolationException;

/** Runs against a real PostgreSQL (Testcontainers): the exclusion constraint does not exist in H2. */
@Import(TestcontainersConfiguration.class)
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class GpuSlotIntegrationTest {

    @Autowired BookingService bookings;
    @Autowired FairShareService fairShare;
    @Autowired MetricsService metrics;
    @Autowired QuotaJobs jobs;
    @Autowired UserRepository users;
    @Autowired GpuRepository gpus;
    @Autowired BookingRepository bookingRepo;
    @Autowired WaitlistRepository waitlist;
    @Autowired UsageSampleRepository samples;
    @Autowired GpuProcessRepository processes;
    @LocalServerPort int port;

    AppUser alice, bob;
    Gpu gpu;
    Instant base;   // an hour boundary, tomorrow

    @BeforeEach
    void reset() {
        waitlist.deleteAll(); bookingRepo.deleteAll(); processes.deleteAll(); samples.deleteAll();
        gpus.deleteAll(); users.deleteAll();
        alice = users.save(new AppUser("alice", 20));
        bob = users.save(new AppUser("bob", 20));
        gpu = gpus.save(new Gpu("a100-box", 0));
        base = Instant.now().plus(1, ChronoUnit.DAYS).truncatedTo(ChronoUnit.HOURS);
    }

    Instant h(int hours) { return base.plus(hours, ChronoUnit.HOURS); }

    @Test
    void overlappingBookingIsRejectedByTheDatabase() {
        bookings.create(alice.getId(), gpu.getId(), h(0), h(2));
        assertThatThrownBy(() -> bookings.create(bob.getId(), gpu.getId(), h(1), h(3)))
                .isInstanceOf(DataIntegrityViolationException.class);
    }

    @Test
    void backToBackBookingsDoNotOverlap() {
        bookings.create(alice.getId(), gpu.getId(), h(0), h(2));
        bookings.create(bob.getId(), gpu.getId(), h(2), h(4));   // [0,2) then [2,4)
        assertThat(bookingRepo.count()).isEqualTo(2);
    }

    @Test
    void cancelledBookingFreesTheSlot() {
        Booking first = bookings.create(alice.getId(), gpu.getId(), h(0), h(2));
        bookings.cancel(first.getId());
        bookings.create(bob.getId(), gpu.getId(), h(0), h(2));
        assertThat(bookingRepo.count()).isEqualTo(2);
    }

    @Test
    void parallelRequestsForTheSameSlotYieldExactlyOneBooking() throws Exception {
        int threads = 8;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch go = new CountDownLatch(1);
        AtomicInteger ok = new AtomicInteger(), conflict = new AtomicInteger();
        List<Future<?>> done = new java.util.ArrayList<>();
        for (int i = 0; i < threads; i++) {
            Long userId = (i % 2 == 0 ? alice : bob).getId();
            done.add(pool.submit(() -> {
                go.await();
                try { bookings.create(userId, gpu.getId(), h(0), h(1)); ok.incrementAndGet(); }
                catch (DataIntegrityViolationException e) { conflict.incrementAndGet(); }
                return null;
            }));
        }
        go.countDown();
        for (Future<?> f : done) f.get(20, TimeUnit.SECONDS);
        pool.shutdown();
        assertThat(ok.get()).isEqualTo(1);
        assertThat(conflict.get()).isEqualTo(threads - 1);
    }

    @Test
    void weeklyQuotaIsEnforced() {
        AppUser small = users.save(new AppUser("small", 2));
        assertThatThrownBy(() -> bookings.create(small.getId(), gpu.getId(), h(0), h(3)))
                .isInstanceOf(Errors.QuotaExceeded.class);
    }

    @Test
    void cancelHandsTheSlotToTheWaitlistedUserWhoUsedTheLeast() {
        AppUser heavy = users.save(new AppUser("heavy", 20));
        AppUser light = users.save(new AppUser("light", 20));
        // heavy already used 6 GPU hours two days ago
        Booking past = new Booking(heavy, gpu, Instant.now().minus(2, ChronoUnit.DAYS),
                Instant.now().minus(2, ChronoUnit.DAYS).plus(6, ChronoUnit.HOURS));
        past.setStatus(Booking.Status.COMPLETED);
        bookingRepo.save(past);
        waitlist.save(new WaitlistEntry(heavy.getId(), gpu.getId(), 2));   // asked first...
        waitlist.save(new WaitlistEntry(light.getId(), gpu.getId(), 2));   // ...but light has used less

        Booking owner = bookings.create(alice.getId(), gpu.getId(), h(0), h(2));
        fairShare.assignFreedSlot(bookings.cancel(owner.getId()));

        List<Booking> confirmed = bookingRepo.findAll().stream()
                .filter(b -> b.getStatus() == Booking.Status.CONFIRMED).toList();
        assertThat(confirmed).hasSize(1);
        assertThat(confirmed.get(0).getStartAt()).isEqualTo(h(0));
        assertThat(waitlist.findAll()).extracting(WaitlistEntry::getUserId).containsExactly(heavy.getId());
    }

    @Test
    void busyGpuWithoutBookingIsFlagged_taggedProcessOfActiveBookingIsNot() {
        // 1) busy GPU, nobody booked it
        metrics.ingest(payload(null));
        jobs.flagUnbooked();
        assertThat(processes.findAll()).allMatch(GpuProcess::isFlagged);

        // 2) booked now, process carries the right booking tag -> fine
        processes.deleteAll();
        Booking now = bookings.create(alice.getId(), gpu.getId(), Instant.now().minusSeconds(600), Instant.now().plusSeconds(3600));
        metrics.ingest(payload(String.valueOf(now.getId())));
        jobs.flagUnbooked();
        assertThat(processes.findAll()).noneMatch(GpuProcess::isFlagged);

        // 3) booked now, but the process is tagged with someone else's booking -> flagged
        processes.deleteAll();
        metrics.ingest(payload("999999"));
        jobs.flagUnbooked();
        assertThat(processes.findAll()).allMatch(GpuProcess::isFlagged);
    }

    private AgentPayload payload(String tag) {
        return new AgentPayload("a100-box",
                List.of(new AgentGpu(0, "GPU-abc", "A100-SXM4-40GB", 80, 30000, 40960, 60)),
                List.of(new AgentProc(0, 4242, 12000, tag)));
    }

    // ---- over HTTP: status codes, JSON, security filter ----

    @Test
    void httpStatusCodes() throws Exception {
        String body = """
                {"userId":%d,"gpuId":%d,"startAt":"%s","endAt":"%s"}""".formatted(alice.getId(), gpu.getId(), h(0), h(2));
        assertThat(post("/api/bookings", body, null).statusCode()).isEqualTo(201);
        assertThat(post("/api/bookings", body, null).statusCode()).isEqualTo(409);        // overlap
        String tooLong = """
                {"userId":%d,"gpuId":%d,"startAt":"%s","endAt":"%s"}""".formatted(alice.getId(), gpu.getId(), h(10), h(30));
        assertThat(post("/api/bookings", tooLong, null).statusCode()).isEqualTo(400);     // >12h
        assertThat(post("/api/bookings", "{}", null).statusCode()).isEqualTo(400);        // validation
    }

    @Test
    void agentEndpointNeedsTheToken() throws Exception {
        String body = """
                {"server":"a100-box","gpus":[{"index":0,"uuid":"GPU-abc","name":"A100","util":5,"memUsed":1,"memTotal":2,"temp":40}],"procs":[]}""";
        assertThat(post("/api/agent/metrics", body, null).statusCode()).isEqualTo(401);
        assertThat(post("/api/agent/metrics", body, "dev-agent-token").statusCode()).isEqualTo(202);
        assertThat(samples.count()).isEqualTo(1);
    }

    @Test
    void historyReturnsRecentSamples() throws Exception {
        metrics.ingest(payload(null));
        Long id = gpus.findAll().get(0).getId();
        HttpResponse<String> r = HttpClient.newHttpClient().send(HttpRequest.newBuilder(
                URI.create("http://localhost:" + port + "/api/gpus/" + id + "/history?minutes=5")).GET().build(),
                HttpResponse.BodyHandlers.ofString());
        assertThat(r.statusCode()).isEqualTo(200);
        assertThat(r.body()).contains("\"util\":80");
    }

    private HttpResponse<String> post(String path, String json, String agentToken) throws Exception {
        HttpRequest.Builder r = HttpRequest.newBuilder(URI.create("http://localhost:" + port + path))
                .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(json));
        if (agentToken != null) r.header("X-Agent-Token", agentToken);
        return HttpClient.newHttpClient().send(r.build(), HttpResponse.BodyHandlers.ofString());
    }
}
