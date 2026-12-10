package com.gpuslot.repository;

import com.gpuslot.entity.Gpu;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

public interface GpuRepository extends JpaRepository<Gpu, Long> {
    Optional<Gpu> findByServerNameAndIdx(String serverName, int idx);
}
