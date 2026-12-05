"""Persist every Kafka event into a typed PostgreSQL table."""
from dataclasses import fields
from robotrack.config import STORAGE_GROUP
from robotrack.generator import Telemetry

COLUMNS = tuple(f.name for f in fields(Telemetry))
INSERT = (
    f"INSERT INTO robot_telemetry ({', '.join(COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(COLUMNS))}) ON CONFLICT (event_id) DO NOTHING"
)


def store(db, event):
    db.execute(INSERT, tuple(event[name] for name in COLUMNS))


if __name__ == "__main__":
    from robotrack.consumer import consume
    consume(STORAGE_GROUP, store)
