"""Environment-based configuration shared by the pipeline services."""
import os

TOPIC = "robot-telemetry"
ALERTS_TOPIC = "robot-alerts"
DEAD_LETTER_TOPIC = "robot-dead-letters"   # messages a consumer could never process (robotrack/consumer.py)
BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
STORAGE_GROUP = "robotrack-storage-v1"
ANALYTICS_GROUP = "robotrack-analytics-v1"
MAINTENANCE_GROUP = "robotrack-maintenance-v1"


READER_USER = "robotrack_reader"


def connect_db(reader=False):
    """Connect as the owner (pipeline services) or, with reader=True, as the read-only user the API uses."""
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.getenv("POSTGRES_DB", "robotrack"),
        user=READER_USER if reader else os.getenv("POSTGRES_USER", "robotrack"),
        password=os.environ["POSTGRES_READER_PASSWORD" if reader else "POSTGRES_PASSWORD"],
        connect_timeout=5,
        options="-c timezone=UTC",
        row_factory=dict_row,
    )
