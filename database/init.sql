CREATE TABLE IF NOT EXISTS robot_telemetry (
    event_id UUID PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL,
    robot_id TEXT NOT NULL,
    joint_id TEXT NOT NULL,
    task_type TEXT NOT NULL,
    sample_index BIGINT NOT NULL CHECK (sample_index >= 0),
    run_id UUID NOT NULL,
    position_deg DOUBLE PRECISION NOT NULL,
    velocity_deg_s DOUBLE PRECISION NOT NULL,
    torque_nm DOUBLE PRECISION NOT NULL CHECK (torque_nm >= 0),
    motor_temperature_c DOUBLE PRECISION NOT NULL,
    vibration_mm_s DOUBLE PRECISION NOT NULL CHECK (vibration_mm_s >= 0),
    power_w DOUBLE PRECISION NOT NULL CHECK (power_w >= 0),
    operating_status TEXT NOT NULL,
    simulated_fault TEXT NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS telemetry_joint_recent ON robot_telemetry (robot_id, joint_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS telemetry_recent ON robot_telemetry (timestamp DESC);

CREATE TABLE IF NOT EXISTS robot_analytics (
    event_id UUID PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL,
    robot_id TEXT NOT NULL,
    joint_id TEXT NOT NULL,
    run_id UUID NOT NULL,
    sample_index BIGINT NOT NULL,
    rolling_temperature_c DOUBLE PRECISION NOT NULL,
    rolling_torque_nm DOUBLE PRECISION NOT NULL,
    rolling_vibration_rms DOUBLE PRECISION NOT NULL,
    temperature_c DOUBLE PRECISION NOT NULL,
    torque_nm DOUBLE PRECISION NOT NULL,
    vibration_mm_s DOUBLE PRECISION NOT NULL,
    window_count INTEGER NOT NULL,
    expected_vibration DOUBLE PRECISION,
    residual DOUBLE PRECISION,
    anomaly_score DOUBLE PRECISION NOT NULL,
    anomaly BOOLEAN NOT NULL,
    baseline DOUBLE PRECISION NOT NULL,
    model_count INTEGER NOT NULL,
    simulated_fault TEXT NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS analytics_joint_sequence ON robot_analytics (run_id, robot_id, joint_id, sample_index DESC);
CREATE INDEX IF NOT EXISTS analytics_recent ON robot_analytics (timestamp DESC);
CREATE INDEX IF NOT EXISTS analytics_joint_recent ON robot_analytics (robot_id, joint_id, timestamp DESC);

-- Running totals, one row. stored_telemetry is the number of raw rows currently kept
-- (+1 per insert by the storage consumer, minus rows pruned by the retention service),
-- so the dashboard reads it instantly instead of counting millions of rows.
-- The pruned_* columns keep all-time history.
CREATE TABLE IF NOT EXISTS pipeline_totals (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    pruned_telemetry BIGINT NOT NULL DEFAULT 0,
    pruned_analytics BIGINT NOT NULL DEFAULT 0,
    last_pruned_at TIMESTAMPTZ,
    stored_telemetry BIGINT
);
INSERT INTO pipeline_totals (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
