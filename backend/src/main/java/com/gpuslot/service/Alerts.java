package com.gpuslot.service;

import com.gpuslot.dto.Dto.Alert;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.stereotype.Component;

/** STOMP alerts: /topic/alerts/{userId} for a person, /topic/alerts/admin for admins. */
@Component
public class Alerts {
    private static final DateTimeFormatter IST = DateTimeFormatter.ofPattern("d MMM, h:mm a").withZone(ZoneId.of("Asia/Kolkata"));
    private final SimpMessagingTemplate broker;

    public Alerts(SimpMessagingTemplate broker) { this.broker = broker; }

    /** Alert text shows lab time (IST), not raw UTC. */
    public static String ist(Instant t) { return IST.format(t); }

    public void toUser(Long userId, String message) { send("/topic/alerts/" + userId, message); }
    public void toAdmins(String message) { send("/topic/alerts/admin", message); }

    private void send(String dest, String message) { broker.convertAndSend(dest, new Alert(message, Instant.now())); }
}
