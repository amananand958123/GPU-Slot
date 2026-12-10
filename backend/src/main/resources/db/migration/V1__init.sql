CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE app_user (
    id BIGSERIAL PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    role VARCHAR(10) NOT NULL DEFAULT 'USER',
    weekly_quota_hours INT NOT NULL DEFAULT 20
);

CREATE TABLE gpu (
    id BIGSERIAL PRIMARY KEY,
    server_name VARCHAR(100) NOT NULL,
    idx INT NOT NULL,
    uuid VARCHAR(80) UNIQUE,
    model VARCHAR(100),
    UNIQUE (server_name, idx)
);

CREATE TABLE booking (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES app_user(id),
    gpu_id BIGINT NOT NULL REFERENCES gpu(id),
    start_at TIMESTAMPTZ NOT NULL,
    end_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(12) NOT NULL DEFAULT 'CONFIRMED',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_at > start_at)
);

-- The database, not Java, rejects overlapping confirmed bookings on one GPU.
-- '[)' lets a booking end at 12:00 while the next one starts at 12:00.
ALTER TABLE booking ADD CONSTRAINT no_overlap
    EXCLUDE USING gist (gpu_id WITH =, tstzrange(start_at, end_at, '[)') WITH &&)
    WHERE (status = 'CONFIRMED');

CREATE INDEX booking_user_start ON booking (user_id, start_at);

CREATE TABLE waitlist_entry (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES app_user(id),
    gpu_id BIGINT NOT NULL REFERENCES gpu(id),
    wanted_hours INT NOT NULL CHECK (wanted_hours > 0),
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, gpu_id)
);

CREATE TABLE usage_sample (
    id BIGSERIAL PRIMARY KEY,
    gpu_id BIGINT NOT NULL REFERENCES gpu(id),
    ts TIMESTAMPTZ NOT NULL,
    util_pct INT NOT NULL,
    mem_used_mb INT NOT NULL,
    mem_total_mb INT NOT NULL,
    temp_c INT NOT NULL
);
CREATE INDEX usage_sample_gpu_ts ON usage_sample (gpu_id, ts DESC);

CREATE TABLE gpu_process (
    id BIGSERIAL PRIMARY KEY,
    gpu_id BIGINT NOT NULL REFERENCES gpu(id),
    ts TIMESTAMPTZ NOT NULL,
    pid BIGINT NOT NULL,
    mem_used_mb INT NOT NULL,
    booking_tag VARCHAR(40),
    flagged BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX gpu_process_ts ON gpu_process (ts);
