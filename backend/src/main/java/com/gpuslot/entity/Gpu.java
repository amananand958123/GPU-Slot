package com.gpuslot.entity;

import jakarta.persistence.*;

@Entity
public class Gpu {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    @Column(nullable = false)
    private String serverName;
    @Column(nullable = false)
    private int idx;
    private String uuid;
    private String model;

    protected Gpu() {}
    public Gpu(String serverName, int idx) { this.serverName = serverName; this.idx = idx; }

    public Long getId() { return id; }
    public String getServerName() { return serverName; }
    public int getIdx() { return idx; }
    public String getUuid() { return uuid; }
    public String getModel() { return model; }
    public void setUuid(String uuid) { this.uuid = uuid; }
    public void setModel(String model) { this.model = model; }
    public String label() { return serverName + "#" + idx; }
}
