package com.gpuslot.repository;

import com.gpuslot.entity.UsageSample;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.*;
import org.springframework.transaction.annotation.Transactional;

public interface UsageSampleRepository extends JpaRepository<UsageSample, Long> {
    Optional<UsageSample> findFirstByGpuIdOrderByTsDesc(Long gpuId);

    List<UsageSample> findByGpuIdAndTsAfterOrderByTsAsc(Long gpuId, Instant since);

    @Transactional
    @Modifying
    @Query("delete from UsageSample s where s.ts < :cutoff")
    int deleteOlderThan(Instant cutoff);
}
