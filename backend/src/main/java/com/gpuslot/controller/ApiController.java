package com.gpuslot.controller;

import com.gpuslot.dto.Dto.*;
import com.gpuslot.entity.*;
import com.gpuslot.exception.Errors;
import com.gpuslot.repository.*;
import com.gpuslot.service.*;
import jakarta.validation.Valid;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api")
class ApiController {
    private final UserRepository users;
    private final GpuRepository gpus;
    private final UsageSampleRepository samples;
    private final WaitlistRepository waitlist;
    private final BookingService bookings;
    private final FairShareService fairShare;
    private final MetricsService metrics;
    private final SimpMessagingTemplate broker;

    ApiController(UserRepository users, GpuRepository gpus, UsageSampleRepository samples,
                  WaitlistRepository waitlist, BookingService bookings, FairShareService fairShare,
                  MetricsService metrics, SimpMessagingTemplate broker) {
        this.users = users; this.gpus = gpus; this.samples = samples;
        this.waitlist = waitlist; this.bookings = bookings; this.fairShare = fairShare;
        this.metrics = metrics; this.broker = broker;
    }

    @PostMapping("/users")
    @ResponseStatus(HttpStatus.CREATED)
    AppUser createUser(@Valid @RequestBody CreateUser r) {
        return users.save(new AppUser(r.username(), r.weeklyQuotaHours() == null ? 20 : r.weeklyQuotaHours()));
    }

    @GetMapping("/users")
    List<AppUser> listUsers() { return users.findAll(); }

    @GetMapping("/users/{id}/usage")
    Usage usage(@PathVariable Long id) { return bookings.usage(id); }

    @GetMapping("/gpus")
    List<GpuView> listGpus() {
        return gpus.findAll().stream().map(g -> new GpuView(g.getId(), g.getServerName(), g.getIdx(), g.getModel(),
                samples.findFirstByGpuIdOrderByTsDesc(g.getId()).map(s -> new GpuMetric(g.getId(), g.getIdx(),
                        s.getUtilPct(), s.getMemUsedMb(), s.getMemTotalMb(), s.getTempC(), s.getTs())).orElse(null),
                bookings.currentFor(g.getId()))).toList();
    }

    @GetMapping("/bookings")
    Page<BookingView> listBookings(@RequestParam Long gpuId,
                                   @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE_TIME) Instant from,
                                   @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE_TIME) Instant to,
                                   Pageable pageable) {
        Instant f = from != null ? from : Instant.now();
        return bookings.list(gpuId, f, to != null ? to : f.plus(7, ChronoUnit.DAYS), pageable);
    }

    @PostMapping("/bookings")
    @ResponseStatus(HttpStatus.CREATED)
    BookingView book(@Valid @RequestBody CreateBooking r) {
        return BookingService.view(bookings.create(r.userId(), r.gpuId(), r.startAt(), r.endAt()));
    }

    @DeleteMapping("/bookings/{id}")
    ResponseEntity<Void> cancel(@PathVariable Long id) {
        fairShare.assignFreedSlot(bookings.cancel(id));
        return ResponseEntity.noContent().build();
    }

    @PostMapping("/waitlist")
    @ResponseStatus(HttpStatus.CREATED)
    Long join(@Valid @RequestBody JoinWaitlist r) {
        users.findById(r.userId()).orElseThrow(() -> new Errors.NotFound("user " + r.userId()));
        gpus.findById(r.gpuId()).orElseThrow(() -> new Errors.NotFound("gpu " + r.gpuId()));
        return waitlist.save(new WaitlistEntry(r.userId(), r.gpuId(), r.wantedHours())).getId();
    }

    @PostMapping("/agent/metrics")
    ResponseEntity<Void> ingest(@Valid @RequestBody AgentPayload p) {
        metrics.ingest(p).forEach(m -> broker.convertAndSend("/topic/gpu/" + m.gpuId(), m));
        return ResponseEntity.accepted().build();
    }
}
