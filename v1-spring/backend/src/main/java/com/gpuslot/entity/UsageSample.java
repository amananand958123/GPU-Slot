package com.gpuslot.entity;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
public class UsageSample {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    private Long gpuId;
    private Instant ts;
    private int utilPct;
    private int memUsedMb;
    private int memTotalMb;
    @Column(name = "temp_c")
    private int tempC;

    protected UsageSample() {}
    public UsageSample(Long gpuId, Instant ts, int utilPct, int memUsedMb, int memTotalMb, int tempC) {
        this.gpuId = gpuId; this.ts = ts; this.utilPct = utilPct;
        this.memUsedMb = memUsedMb; this.memTotalMb = memTotalMb; this.tempC = tempC;
    }

    public Long getGpuId() { return gpuId; }
    public Instant getTs() { return ts; }
    public int getUtilPct() { return utilPct; }
    public int getMemUsedMb() { return memUsedMb; }
    public int getMemTotalMb() { return memTotalMb; }
    public int getTempC() { return tempC; }
}
