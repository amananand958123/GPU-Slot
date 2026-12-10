package com.gpuslot.repository;

import com.gpuslot.entity.UsageSample;
import java.time.Instant;
import java.util.Optional;
import org.springframework.data.jpa.repository.*;
import org.springframework.transaction.annotation.Transactional;

public interface UsageSampleRepository extends JpaRepository<UsageSample, Long> {
    Optional<UsageSample> findFirstByGpuIdOrderByTsDesc(Long gpuId);

    @Transactional
    @Modifying
    @Query("delete from UsageSample s where s.ts < :cutoff")
    int deleteOlderThan(Instant cutoff);
}
