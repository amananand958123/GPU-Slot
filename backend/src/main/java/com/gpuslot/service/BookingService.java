package com.gpuslot.service;

import com.gpuslot.dto.Dto.BookingView;
import com.gpuslot.dto.Dto.Usage;
import com.gpuslot.entity.*;
import com.gpuslot.exception.Errors;
import com.gpuslot.repository.*;
import java.time.*;
import java.time.temporal.ChronoUnit;
import java.time.temporal.TemporalAdjusters;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class BookingService {
    private static final ZoneId LAB_ZONE = ZoneId.of("Asia/Kolkata");   // quota weeks start Monday 00:00 IST
    private static final Duration MAX_BOOKING = Duration.ofHours(12);

    private final BookingRepository bookings;
    private final UserRepository users;
    private final GpuRepository gpus;

    public BookingService(BookingRepository bookings, UserRepository users, GpuRepository gpus) {
        this.bookings = bookings; this.users = users; this.gpus = gpus;
    }

    // Deliberately not @Transactional: saveAndFlush runs in its own transaction, so the database's
    // exclusion-constraint error surfaces here as a plain DataIntegrityViolationException (-> 409).
    // ponytail: quota check and insert are not atomic; two parallel bookings by one user can overshoot.
    public Booking create(Long userId, Long gpuId, Instant start, Instant end) {
        if (!end.isAfter(start)) throw new IllegalArgumentException("endAt must be after startAt");
        if (!end.isAfter(Instant.now())) throw new IllegalArgumentException("booking is in the past");
        if (Duration.between(start, end).compareTo(MAX_BOOKING) > 0) throw new IllegalArgumentException("max booking length is 12 hours");
        AppUser user = users.findById(userId).orElseThrow(() -> new Errors.NotFound("user " + userId));
        Gpu gpu = gpus.findById(gpuId).orElseThrow(() -> new Errors.NotFound("gpu " + gpuId));

        double hours = Duration.between(start, end).toMinutes() / 60.0;
        Instant weekStart = weekStart(start);
        double used = bookings.hoursBetween(userId, weekStart, weekStart.plus(7, ChronoUnit.DAYS));
        if (used + hours > user.getWeeklyQuotaHours()) {
            throw new Errors.QuotaExceeded("weekly quota is %dh, already booked %.1fh, requested %.1fh"
                    .formatted(user.getWeeklyQuotaHours(), used, hours));
        }
        return bookings.saveAndFlush(new Booking(user, gpu, start, end));
    }

    @Transactional
    public BookingView cancel(Long bookingId) {
        Booking b = bookings.findById(bookingId).orElseThrow(() -> new Errors.NotFound("booking " + bookingId));
        if (b.getStatus() != Booking.Status.CONFIRMED) throw new IllegalArgumentException("only CONFIRMED bookings can be cancelled");
        b.setStatus(Booking.Status.CANCELLED);
        return view(b);   // mapped inside the transaction: user/gpu are lazy
    }

    @Transactional(readOnly = true)
    public BookingView currentFor(Long gpuId) {
        Instant now = Instant.now();
        return bookings.findFirstByGpuIdAndStatusAndStartAtLessThanEqualAndEndAtGreaterThan(
                gpuId, Booking.Status.CONFIRMED, now, now).map(BookingService::view).orElse(null);
    }

    @Transactional(readOnly = true)   // lazy user/gpu are read while mapping, so we need the session open
    public Page<BookingView> list(Long gpuId, Instant from, Instant to, Pageable pageable) {
        return bookings.findInWindow(gpuId, from, to, Booking.Status.CANCELLED, pageable).map(BookingService::view);
    }

    public Usage usage(Long userId) {
        AppUser user = users.findById(userId).orElseThrow(() -> new Errors.NotFound("user " + userId));
        Instant ws = weekStart(Instant.now());
        return new Usage(bookings.hoursBetween(userId, ws, ws.plus(7, ChronoUnit.DAYS)), user.getWeeklyQuotaHours());
    }

    public static BookingView view(Booking b) {
        return new BookingView(b.getId(), b.getUser().getId(), b.getUser().getUsername(), b.getGpu().getId(),
                b.getGpu().label(), b.getStartAt(), b.getEndAt(), b.getStatus().name());
    }

    private static Instant weekStart(Instant t) {
        return t.atZone(LAB_ZONE).toLocalDate().with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
                .atStartOfDay(LAB_ZONE).toInstant();
    }
}
