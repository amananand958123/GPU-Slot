package com.gpuslot.service;

import com.gpuslot.dto.Dto.BookingView;
import com.gpuslot.entity.Booking;
import com.gpuslot.entity.WaitlistEntry;
import com.gpuslot.exception.Errors;
import com.gpuslot.repository.WaitlistRepository;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

@Service
public class FairShareService {
    private final WaitlistRepository waitlist;
    private final BookingService bookings;
    private final Alerts alerts;

    public FairShareService(WaitlistRepository waitlist, BookingService bookings, Alerts alerts) {
        this.waitlist = waitlist; this.bookings = bookings; this.alerts = alerts;
    }

    /**
     * A booking was cancelled: hand its remaining time to the waitlisted user who has used the
     * fewest GPU hours in the last 7 days. Users over their weekly quota are skipped.
     * ponytail: only the cancelled window is offered, not any free time next to it; no usage decay (Slurm-style).
     */
    public void assignFreedSlot(BookingView cancelled) {
        Instant now = Instant.now();
        Instant from = cancelled.startAt().isAfter(now) ? cancelled.startAt() : now;
        long gapMinutes = Duration.between(from, cancelled.endAt()).toMinutes();
        if (gapMinutes <= 0) return;
        Long gpuId = cancelled.gpuId();

        for (Long entryId : waitlist.rank(gpuId, now.minus(7, ChronoUnit.DAYS))) {
            WaitlistEntry w = waitlist.findById(entryId).orElse(null);
            if (w == null) continue;
            Instant end = from.plus(Math.min(w.getWantedHours() * 60L, gapMinutes), ChronoUnit.MINUTES);
            try {
                Booking b = bookings.create(w.getUserId(), gpuId, from, end);
                waitlist.delete(w);
                alerts.toUser(w.getUserId(), "You got GPU %s from %s to %s (freed from the waitlist)"
                        .formatted(b.getGpu().label(), Alerts.ist(from), Alerts.ist(end)));
                return;
            } catch (Errors.QuotaExceeded e) {
                // over quota: next person in line
            } catch (DataIntegrityViolationException e) {
                return;   // someone else took the slot meanwhile
            }
        }
    }
}
