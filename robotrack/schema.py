"""Schema additions applied at service startup, so an existing database upgrades in place."""
from pathlib import Path

INIT_SQL = Path(__file__).resolve().parents[1] / "database" / "init.sql"


def ensure(db):
    """Run database/init.sql: every statement in it is idempotent (IF NOT EXISTS / ON CONFLICT)."""
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(706)")   # services may start at the same time
        db.execute(INIT_SQL.read_text())
