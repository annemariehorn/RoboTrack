"""Messages that can never be processed are set aside; outages still stop the consumer."""
import json
import logging
from contextlib import contextmanager

import psycopg
import pytest
from confluent_kafka import KafkaException

from robotrack import consumer
from robotrack.config import DEAD_LETTER_TOPIC

LOG = logging.getLogger("test")


class Msg:
    def __init__(self, value, key=b"ROBOT-01", offset=7):
        self._value, self._key, self._offset = value, key, offset

    def value(self): return self._value
    def key(self): return self._key
    def topic(self): return "robot-telemetry"
    def partition(self): return 2
    def offset(self): return self._offset


class DB:
    """Rows written inside a transaction are kept only if it completes, like PostgreSQL."""

    def __init__(self, recent=0):
        self.recent, self.rows, self._pending = recent, [], None

    @contextmanager
    def transaction(self):
        self._pending = []
        try:
            yield
            self.rows += self._pending
        finally:
            self._pending = None

    def execute(self, sql, params=()):
        assert self._pending is not None, "every statement runs inside a transaction"
        if "count(*)" in sql:
            return type("R", (), {"fetchone": lambda _: {"n": self.recent}})()
        self._pending.append((sql.split()[2] if sql.lstrip().startswith("INSERT") else sql, params))


class Producer:
    def __init__(self, undelivered=0):
        self.sent, self.undelivered = [], undelivered

    def produce(self, topic, key, value, headers):
        self.sent.append((topic, key, value, headers))

    def flush(self, timeout):
        return self.undelivered


def event(**extra):
    return json.dumps({"robot_id": "ROBOT-01", "joint_id": "J2", **extra}).encode()


def run(msg, handler, db=None, producer=None):
    db, producer = db or DB(), producer or Producer()
    handled = consumer.handle(db, producer, "robotrack-storage-v1", msg, handler, LOG)
    return handled, db, producer


def test_a_good_message_is_handled():
    handled, db, producer = run(Msg(event()), lambda db, e: db.execute("INSERT INTO robot_telemetry", (e,)))
    assert handled and producer.sent == [] and [t for t, _ in db.rows] == ["robot_telemetry"]


@pytest.mark.parametrize("msg", [Msg(b"not json"), Msg(b"[1, 2]"), Msg(event(), key=b"ROBOT-02"),
                                 Msg(event(), key=None), Msg(json.dumps({"joint_id": "J2"}).encode()),
                                 Msg(None)])
def test_a_malformed_message_is_set_aside(msg):
    handled, db, producer = run(msg, lambda db, e: pytest.fail("the handler should not see it"))
    assert not handled
    [(topic, key, value, headers)] = producer.sent
    assert topic == DEAD_LETTER_TOPIC and key == msg.key() and value == msg.value()
    assert headers["source_topic"] == "robot-telemetry" and headers["source_offset"] == "7"
    assert headers["consumer_group"] == "robotrack-storage-v1"
    [(table, params)] = db.rows
    assert table == "dead_letters" and params[:4] == ("robotrack-storage-v1", "robot-telemetry", 2, 7)


def test_a_value_the_database_rejects_is_set_aside_and_its_writes_rolled_back():
    def handler(db, e):
        db.execute("INSERT INTO robot_telemetry", (e,))
        raise psycopg.errors.CheckViolation("torque_nm >= 0")

    handled, db, producer = run(Msg(event()), handler)
    assert not handled and [t for t, _ in db.rows] == ["dead_letters"]
    assert db.rows[0][1][5] == "CheckViolation: torque_nm >= 0"


@pytest.mark.parametrize("error", [psycopg.OperationalError("connection lost"), KafkaException("broker down"),
                                   RuntimeError("unexpected")])
def test_an_outage_or_unknown_error_still_stops_the_consumer(error):
    def handler(db, e):
        raise error

    with pytest.raises(type(error)):
        run(Msg(event()), handler)


def test_too_many_set_aside_in_a_row_stops_instead():
    db, producer = DB(recent=consumer.DEAD_LETTER_BUDGET), Producer()
    with pytest.raises(RuntimeError, match="stopping instead"):
        run(Msg(b"not json"), None, db, producer)
    assert producer.sent == [] and db.rows == []


def test_a_dead_letter_kafka_could_not_take_is_not_recorded_or_committed():
    db = DB()
    with pytest.raises(KafkaException):
        run(Msg(b"not json"), None, db, Producer(undelivered=1))
    assert db.rows == []


def test_any_bytes_can_be_recorded():
    handled, db, _ = run(Msg(b"\x00\xff{", key=b"ROBOT-01\x00"), None)
    params = db.rows[0][1]
    assert not handled and "\x00" not in params[4] + params[6] and params[6] == "\ufffd\ufffd{"
