package com.gpuslot.service;

import com.gpuslot.entity.*;
import com.gpuslot.repository.*;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

@Component
public class QuotaJobs {
    private final BookingRepository bookings;
    private final GpuRepository gpus;
    private final GpuProcessRepository processes;
    private final UsageSampleRepository samples;
    private final Alerts alerts;

    public QuotaJobs(BookingRepository bookings, GpuRepository gpus, GpuProcessRepository processes,
                     UsageSampleRepository samples, Alerts alerts) {
        this.bookings = bookings; this.gpus = gpus; this.processes = processes; this.samples = samples; this.alerts = alerts;
    }

    @Scheduled(fixedRate = 60_000, initialDelay = 60_000)
    public void warnEndingSoon() {
        Instant now = Instant.now();
        for (Booking b : bookings.findByStatusAndEndAtBetween(Booking.Status.CONFIRMED,
                now.plus(9, ChronoUnit.MINUTES), now.plus(10, ChronoUnit.MINUTES))) {
            alerts.toUser(b.getUser().getId(), "Your GPU slot ends in about 10 minutes (" + Alerts.ist(b.getEndAt()) + " IST)");
        }
    }

    @Scheduled(fixedRate = 60_000, initialDelay = 60_000)
    public void completeBookings() {
        bookings.markEnded(Booking.Status.CONFIRMED, Booking.Status.COMPLETED, Instant.now());
    }

    /**
     * Flags GPU activity nobody booked. We never kill anything: the agent would need root, and
     * killing the wrong training job is worse than a warning.
     * ponytail: a persisting rogue process re-alerts every minute; add a per-GPU cooldown if that gets noisy.
     */
    @Scheduled(fixedRate = 60_000, initialDelay = 60_000)
    @Transactional
    public void flagUnbooked() {
        Instant now = Instant.now();
        Instant since = now.minusSeconds(90);
        for (Long gpuId : processes.gpuIdsWithProcessesSince(since)) {
            List<GpuProcess> fresh = processes.findByGpuIdAndTsAfterAndFlaggedFalse(gpuId, since);
            var active = bookings.findFirstByGpuIdAndStatusAndStartAtLessThanEqualAndEndAtGreaterThan(
                    gpuId, Booking.Status.CONFIRMED, now, now);
            List<GpuProcess> bad = active.isEmpty() ? fresh : fresh.stream()
                    .filter(p -> p.getBookingTag() != null && !p.getBookingTag().equals(String.valueOf(active.get().getId())))
                    .toList();
            if (bad.isEmpty()) continue;
            bad.forEach(p -> p.setFlagged(true));
            String gpu = gpus.findById(gpuId).map(Gpu::label).orElse("gpu " + gpuId);
            if (active.isEmpty()) {
                alerts.toAdmins("GPU " + gpu + " is busy but nobody has it booked right now");
            } else {
                alerts.toUser(active.get().getUser().getId(), "A process on " + gpu + " is tagged with a different booking");
            }
        }
    }

    @Scheduled(cron = "0 0 3 * * *")
    public void pruneSamples() {
        Instant cutoff = Instant.now().minus(24, ChronoUnit.HOURS);
        samples.deleteOlderThan(cutoff);
        processes.deleteOlderThan(cutoff);
    }
}
