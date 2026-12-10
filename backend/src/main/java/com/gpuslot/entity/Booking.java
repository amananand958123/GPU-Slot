package com.gpuslot.entity;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
public class Booking {
    public enum Status { CONFIRMED, CANCELLED, COMPLETED }

    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    // LAZY on purpose: listing bookings is where the N+1 query shows up (see BookingRepository).
    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    private AppUser user;
    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    private Gpu gpu;
    @Column(nullable = false)
    private Instant startAt;
    @Column(nullable = false)
    private Instant endAt;
    @Enumerated(EnumType.STRING) @Column(nullable = false)
    private Status status = Status.CONFIRMED;
    @Column(nullable = false, insertable = false, updatable = false)
    private Instant createdAt;

    protected Booking() {}
    public Booking(AppUser user, Gpu gpu, Instant startAt, Instant endAt) {
        this.user = user; this.gpu = gpu; this.startAt = startAt; this.endAt = endAt;
    }

    public Long getId() { return id; }
    public AppUser getUser() { return user; }
    public Gpu getGpu() { return gpu; }
    public Instant getStartAt() { return startAt; }
    public Instant getEndAt() { return endAt; }
    public Status getStatus() { return status; }
    public void setStatus(Status status) { this.status = status; }
}
