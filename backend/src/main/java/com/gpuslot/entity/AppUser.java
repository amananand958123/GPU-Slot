package com.gpuslot.entity;

import jakarta.persistence.*;

@Entity
@Table(name = "app_user")
public class AppUser {
    public enum Role { USER, ADMIN }

    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    @Column(nullable = false, unique = true)
    private String username;
    @Enumerated(EnumType.STRING) @Column(nullable = false)
    private Role role = Role.USER;
    @Column(nullable = false)
    private int weeklyQuotaHours = 20;

    protected AppUser() {}
    public AppUser(String username, int weeklyQuotaHours) {
        this.username = username;
        this.weeklyQuotaHours = weeklyQuotaHours;
    }

    public Long getId() { return id; }
    public String getUsername() { return username; }
    public Role getRole() { return role; }
    public int getWeeklyQuotaHours() { return weeklyQuotaHours; }
}
