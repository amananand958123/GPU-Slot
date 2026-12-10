package com.gpuslot.entity;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
public class WaitlistEntry {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    @Column(nullable = false)
    private Long userId;
    @Column(nullable = false)
    private Long gpuId;
    @Column(nullable = false)
    private int wantedHours;
    @Column(nullable = false, insertable = false, updatable = false)
    private Instant requestedAt;

    protected WaitlistEntry() {}
    public WaitlistEntry(Long userId, Long gpuId, int wantedHours) {
        this.userId = userId; this.gpuId = gpuId; this.wantedHours = wantedHours;
    }

    public Long getId() { return id; }
    public Long getUserId() { return userId; }
    public Long getGpuId() { return gpuId; }
    public int getWantedHours() { return wantedHours; }
}
