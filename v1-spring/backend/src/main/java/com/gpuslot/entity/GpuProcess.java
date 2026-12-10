package com.gpuslot.entity;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
public class GpuProcess {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    private Long gpuId;
    private Instant ts;
    private long pid;
    private int memUsedMb;
    private String bookingTag;
    private boolean flagged;

    protected GpuProcess() {}
    public GpuProcess(Long gpuId, Instant ts, long pid, int memUsedMb, String bookingTag) {
        this.gpuId = gpuId; this.ts = ts; this.pid = pid;
        this.memUsedMb = memUsedMb; this.bookingTag = bookingTag;
    }

    public Long getGpuId() { return gpuId; }
    public String getBookingTag() { return bookingTag; }
    public boolean isFlagged() { return flagged; }
    public void setFlagged(boolean flagged) { this.flagged = flagged; }
}
