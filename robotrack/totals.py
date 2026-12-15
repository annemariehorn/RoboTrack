"""The single-row pipeline_totals table, shared by the storage consumer and the retention service."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_totals (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    pruned_telemetry BIGINT NOT NULL DEFAULT 0,
    pruned_analytics BIGINT NOT NULL DEFAULT 0,
    last_pruned_at TIMESTAMPTZ
);
INSERT INTO pipeline_totals (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
ALTER TABLE pipeline_totals ADD COLUMN IF NOT EXISTS stored_telemetry BIGINT;
"""


def ensure(db):
    """Create or upgrade the table, and seed the running count once.

    Databases created before the running count existed have stored_telemetry = NULL;
    they are seeded with one full count. The row is locked while counting so a
    concurrent prune waits and then subtracts from the seeded value.
    """
    with db.transaction():
        db.execute(SCHEMA)
        db.execute("LOCK TABLE pipeline_totals IN SHARE ROW EXCLUSIVE MODE")
        db.execute("""UPDATE pipeline_totals
                      SET stored_telemetry = (SELECT count(*) FROM robot_telemetry)
                      WHERE stored_telemetry IS NULL""")
