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
-- Columns added with the fault classifier (robotrack/schema.py adds them to older databases too).
ALTER TABLE robot_analytics
    ADD COLUMN IF NOT EXISTS velocity_deg_s DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS torque_baseline DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS temperature_baseline DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS ml_label TEXT,
    ADD COLUMN IF NOT EXISTS ml_confidence DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS ml_fault_probability DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS ml_smoothed DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS alert_active BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS normal_streak INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS alert_opened_sample BIGINT;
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

-- Maintenance work orders, written by the maintenance consumer from the robot-alerts topic.
CREATE TABLE IF NOT EXISTS work_orders (
    id UUID PRIMARY KEY,
    number BIGINT GENERATED ALWAYS AS IDENTITY (START WITH 1001) UNIQUE,
    robot_id TEXT NOT NULL,
    joint_id TEXT NOT NULL,
    run_id UUID NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    status TEXT NOT NULL CHECK (status IN ('open', 'resolved', 'closed')),
    cause TEXT,
    confidence DOUBLE PRECISION,
    votes JSONB NOT NULL DEFAULT '{}',
    by_vibration_model BOOLEAN NOT NULL DEFAULT false,
    by_classifier BOOLEAN NOT NULL DEFAULT false,
    peak_score DOUBLE PRECISION NOT NULL DEFAULT 0,
    peak_temperature_excess DOUBLE PRECISION NOT NULL DEFAULT 0,
    severity TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    simulated_fault TEXT,
    truth_votes JSONB NOT NULL DEFAULT '{}',
    updates INTEGER NOT NULL DEFAULT 0,
    last_sample_index BIGINT NOT NULL,
    last_update_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS work_orders_recent ON work_orders (opened_at DESC);
CREATE INDEX IF NOT EXISTS work_orders_open ON work_orders (status) WHERE status = 'open';

-- Nightly results written by the Prefect flow (robotrack/flows.py, robotrack/health.py).
-- One row per day and fault type (plus 'all'): the live alert system scored against the simulator's labels.
CREATE TABLE IF NOT EXISTS model_health_daily (
    day DATE NOT NULL,
    fault TEXT NOT NULL,
    faults INTEGER NOT NULL,
    caught INTEGER NOT NULL,
    cause_correct INTEGER NOT NULL,
    median_seconds_to_work_order DOUBLE PRECISION,
    false_work_orders INTEGER,
    computed_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (day, fault)
);
CREATE TABLE IF NOT EXISTS data_quality_daily (
    day DATE NOT NULL,
    check_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pass', 'warn', 'fail')),
    value DOUBLE PRECISION NOT NULL,
    detail TEXT NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (day, check_name)
);

-- Real robot data (voraus-AD), replayed live by robotrack/realdata.py: one row per recorded work cycle.
-- label and anomaly are the dataset's ground truth, stored for scoring only; the detector never sees them.
CREATE TABLE IF NOT EXISTS real_robot_cycles (
    replay_id UUID NOT NULL,
    seq INTEGER NOT NULL,
    sample INTEGER NOT NULL,
    session TEXT NOT NULL,
    label TEXT NOT NULL,
    anomaly BOOLEAN NOT NULL,
    duration_s DOUBLE PRECISION NOT NULL CHECK (duration_s > 0),
    score DOUBLE PRECISION NOT NULL,
    threshold DOUBLE PRECISION NOT NULL,
    flagged BOOLEAN NOT NULL,
    top_summary TEXT NOT NULL,
    top_deviation DOUBLE PRECISION NOT NULL,
    detector_id TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (replay_id, seq)
);
CREATE INDEX IF NOT EXISTS real_robot_cycles_recent ON real_robot_cycles (processed_at DESC);

-- Messages a consumer set aside because they could never be processed (robotrack/consumer.py). The original
-- bytes are also on the robot-dead-letters topic; this table makes them visible and is pruned like the rest.
CREATE TABLE IF NOT EXISTS dead_letters (
    id BIGSERIAL PRIMARY KEY,
    failed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    consumer_group TEXT NOT NULL,
    topic TEXT NOT NULL,
    kafka_partition INTEGER NOT NULL,
    kafka_offset BIGINT NOT NULL,
    message_key TEXT,
    error TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (consumer_group, topic, kafka_partition, kafka_offset)
);
CREATE INDEX IF NOT EXISTS dead_letters_recent ON dead_letters (failed_at DESC);
