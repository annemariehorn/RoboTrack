"""Schema additions applied at service startup, so an existing database upgrades in place."""
import logging
import os
from pathlib import Path

from robotrack.config import READER_USER

INIT_SQL = Path(__file__).resolve().parents[1] / "database" / "init.sql"


def ensure(db):
    """Run database/init.sql (every statement in it is idempotent) and set up the API's read-only user."""
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(706)")   # services may start at the same time
        db.execute(INIT_SQL.read_text())
        try:
            with db.transaction():   # a savepoint: if this fails, the pipeline still starts; only the API can't read
                ensure_reader(db, os.getenv("POSTGRES_READER_PASSWORD"))
        except Exception:
            logging.getLogger(__name__).exception("Could not set up the read-only database user")


def ensure_reader(db, password):
    """A login that can only read: SELECT on every table, read-only transactions, 5 s query limit.

    Tables created later by the owner (for example by the nightly flow) are readable too, through default
    privileges. Without a password configured the user is left alone, so older settings files keep working.
    """
    if not password:
        return
    from psycopg import sql

    role, db_name = sql.Identifier(READER_USER), sql.Identifier(db.info.dbname)
    if not db.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (READER_USER,)).fetchone():
        db.execute(sql.SQL("CREATE ROLE {} LOGIN").format(role))
    db.execute(sql.SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 20 "
                       "PASSWORD {}").format(role, sql.Literal(password)))
    for setting in ("SET default_transaction_read_only = on", "SET statement_timeout = '5s'"):
        db.execute(sql.SQL("ALTER ROLE {} " + setting).format(role))
    db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db_name, role))
    db.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    db.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(role))
    db.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}").format(role))
