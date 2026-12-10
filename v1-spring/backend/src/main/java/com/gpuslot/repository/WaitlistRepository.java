package com.gpuslot.repository;

import com.gpuslot.entity.WaitlistEntry;
import java.time.Instant;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;

public interface WaitlistRepository extends JpaRepository<WaitlistEntry, Long> {

    /** Fair share: fewest GPU hours used since :since goes first, ties broken by who asked first. */
    @Query(value = """
            select w.id from waitlist_entry w
            left join booking b on b.user_id = w.user_id and b.status in ('CONFIRMED', 'COMPLETED')
                 and b.start_at >= :since and b.start_at < now()
            where w.gpu_id = :gpuId
            group by w.id, w.requested_at
            order by coalesce(sum(extract(epoch from (b.end_at - b.start_at))), 0), w.requested_at
            """, nativeQuery = true)
    List<Long> rank(Long gpuId, Instant since);
}
