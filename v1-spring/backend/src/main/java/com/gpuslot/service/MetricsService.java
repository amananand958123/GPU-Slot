package com.gpuslot.service;

import com.gpuslot.dto.Dto.*;
import com.gpuslot.entity.*;
import com.gpuslot.repository.*;
import java.time.Instant;
import java.util.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class MetricsService {
    private final GpuRepository gpus;
    private final UsageSampleRepository samples;
    private final GpuProcessRepository processes;

    public MetricsService(GpuRepository gpus, UsageSampleRepository samples, GpuProcessRepository processes) {
        this.gpus = gpus; this.samples = samples; this.processes = processes;
    }

    /** Stores one agent push and returns the per-GPU metrics to broadcast. Unknown GPUs are registered on first sight. */
    @Transactional
    public List<GpuMetric> ingest(AgentPayload p) {
        Instant now = Instant.now();
        Map<Integer, Gpu> byIndex = new HashMap<>();
        List<GpuMetric> out = new ArrayList<>();
        for (AgentGpu g : p.gpus()) {
            Gpu gpu = gpus.findByServerNameAndIdx(p.server(), g.index()).orElseGet(() -> new Gpu(p.server(), g.index()));
            gpu.setUuid(g.uuid());
            gpu.setModel(g.name());
            gpu = gpus.save(gpu);
            byIndex.put(g.index(), gpu);
            samples.save(new UsageSample(gpu.getId(), now, g.util(), g.memUsed(), g.memTotal(), g.temp()));
            out.add(new GpuMetric(gpu.getId(), g.index(), g.util(), g.memUsed(), g.memTotal(), g.temp(), now));
        }
        for (AgentProc pr : p.procs()) {
            Gpu gpu = pr.gpuIndex() == null ? null : byIndex.get(pr.gpuIndex());
            if (gpu != null) processes.save(new GpuProcess(gpu.getId(), now, pr.pid(), pr.memUsed(), pr.bookingTag()));
        }
        return out;
    }
}
