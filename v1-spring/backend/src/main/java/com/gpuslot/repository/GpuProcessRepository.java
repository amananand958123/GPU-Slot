package com.gpuslot.repository;

import com.gpuslot.entity.GpuProcess;
import java.time.Instant;
import java.util.List;
import org.springframework.data.jpa.repository.*;
import org.springframework.transaction.annotation.Transactional;

public interface GpuProcessRepository extends JpaRepository<GpuProcess, Long> {
    @Query("select distinct p.gpuId from GpuProcess p where p.ts > :since")
    List<Long> gpuIdsWithProcessesSince(Instant since);

    List<GpuProcess> findByGpuIdAndTsAfterAndFlaggedFalse(Long gpuId, Instant since);

    @Transactional
    @Modifying
    @Query("delete from GpuProcess p where p.ts < :cutoff")
    int deleteOlderThan(Instant cutoff);
}
