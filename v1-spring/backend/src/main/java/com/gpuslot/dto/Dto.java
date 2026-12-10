package com.gpuslot.dto;

import jakarta.validation.constraints.*;
import java.time.Instant;
import java.util.List;

public final class Dto {
    private Dto() {}

    public record CreateUser(@NotBlank String username, @Positive Integer weeklyQuotaHours) {}
    public record CreateBooking(@NotNull Long userId, @NotNull Long gpuId, @NotNull Instant startAt, @NotNull Instant endAt) {}
    public record JoinWaitlist(@NotNull Long userId, @NotNull Long gpuId, @Positive int wantedHours) {}

    public record BookingView(Long id, Long userId, String username, Long gpuId, String gpu,
                              Instant startAt, Instant endAt, String status) {}
    public record Usage(double hoursThisWeek, int weeklyQuotaHours) {}
    public record GpuMetric(Long gpuId, int index, int util, int memUsed, int memTotal, int temp, Instant ts) {}
    public record GpuView(Long id, String server, int index, String model, GpuMetric latest, BookingView current) {}
    public record Alert(String message, Instant at) {}

    // What the agent on the GPU server sends.
    public record AgentGpu(int index, String uuid, String name, int util, int memUsed, int memTotal, int temp) {}
    public record AgentProc(Integer gpuIndex, long pid, int memUsed, String bookingTag) {}
    public record AgentPayload(@NotBlank String server, @NotNull List<AgentGpu> gpus, @NotNull List<AgentProc> procs) {}
}
