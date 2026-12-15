"""Persist every Kafka event into a typed PostgreSQL table."""
from dataclasses import fields
from robotrack.config import STORAGE_GROUP
from robotrack.generator import Telemetry

COLUMNS = tuple(f.name for f in fields(Telemetry))
INSERT = (
    f"INSERT INTO robot_telemetry ({', '.join(COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(COLUMNS))}) ON CONFLICT (event_id) DO NOTHING"
)


COUNT = "UPDATE pipeline_totals SET stored_telemetry = stored_telemetry + 1"


def store(db, event):
    """Insert one reading and add it to the running count in the same transaction.

    A redelivered event hits ON CONFLICT DO NOTHING (rowcount 0) and is not counted twice.
    """
    if db.execute(INSERT, tuple(event[name] for name in COLUMNS)).rowcount:
        db.execute(COUNT)


if __name__ == "__main__":
    from robotrack.config import connect_db
    from robotrack.consumer import consume
    from robotrack.totals import ensure
    with connect_db() as db:
        ensure(db)
    consume(STORAGE_GROUP, store)
