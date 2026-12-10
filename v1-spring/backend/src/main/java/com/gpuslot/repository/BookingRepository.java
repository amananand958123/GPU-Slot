package com.gpuslot.repository;

import com.gpuslot.entity.Booking;
import com.gpuslot.entity.Booking.Status;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.*;
import org.springframework.transaction.annotation.Transactional;

public interface BookingRepository extends JpaRepository<Booking, Long> {

    // The @EntityGraph is the N+1 fix: without it Hibernate runs one extra query per row
    // for booking.user and booking.gpu (both LAZY). Remove it and watch show-sql to see the difference.
    @EntityGraph(attributePaths = {"user", "gpu"})
    @Query("select b from Booking b where b.gpu.id = :gpuId and b.status <> :excluded "
         + "and b.startAt < :to and b.endAt > :from order by b.startAt")
    Page<Booking> findInWindow(Long gpuId, Instant from, Instant to, Status excluded, Pageable pageable);

    Optional<Booking> findFirstByGpuIdAndStatusAndStartAtLessThanEqualAndEndAtGreaterThan(
            Long gpuId, Status status, Instant now, Instant sameNow);

    @EntityGraph(attributePaths = "user")
    List<Booking> findByStatusAndEndAtBetween(Status status, Instant from, Instant to);

    @Query(value = """
            select cast(coalesce(sum(extract(epoch from (end_at - start_at))), 0) / 3600.0 as double precision)
            from booking
            where user_id = :userId and status in ('CONFIRMED', 'COMPLETED')
              and start_at >= :from and start_at < :to
            """, nativeQuery = true)
    double hoursBetween(Long userId, Instant from, Instant to);

    @Transactional
    @Modifying
    @Query("update Booking b set b.status = :to where b.status = :from and b.endAt < :now")
    int markEnded(Status from, Status to, Instant now);
}
