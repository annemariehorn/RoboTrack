"""At-least-once consumption: commit Kafka offset only after DB commit.

A message that can never be processed (it isn't valid JSON, lacks a field, has the wrong key, or holds a value
the database rejects) is set aside instead of stopping the consumer: the original bytes go to the dead-letter
topic, a row goes into `dead_letters`, and its offset is committed. Outages (database or Kafka unreachable)
still stop the consumer, so the message is retried after the restart. If one consumer sets aside
DEAD_LETTER_BUDGET messages within DEAD_LETTER_WINDOW, the code is more likely broken than the data, so it stops
rather than discard the stream.
"""
import json
import logging
import signal

from confluent_kafka import Consumer, KafkaException, Producer
from robotrack.config import BOOTSTRAP, DEAD_LETTER_TOPIC, TOPIC, connect_db

DEAD_LETTER_BUDGET = 20
DEAD_LETTER_WINDOW = "10 minutes"
PAYLOAD_CHARS = 2000


def permanent_errors():
    """Errors caused by the message itself: retrying it would fail the same way."""
    from psycopg import errors

    return (ValueError, KeyError, TypeError, errors.DataError, errors.IntegrityError)


def decode(msg):
    event = json.loads(msg.value())
    if not isinstance(event, dict):
        raise ValueError("message is not a JSON object")
    key = msg.key()
    if key is None or key.decode() != event["robot_id"]:
        raise ValueError("Unexpected Kafka message key")
    return event


def text(value):
    """Any bytes or string as text PostgreSQL will store: invalid UTF-8 and NUL bytes become \ufffd."""
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    return (value or "").replace("\x00", "\ufffd")[:PAYLOAD_CHARS]


def dead_letter(db, producer, group_id, msg, error, budget=DEAD_LETTER_BUDGET):
    """Set a message aside: copy it to the dead-letter topic, record it, and let the consumer move on."""
    reason = f"{type(error).__name__}: {error}"[:500]
    with db.transaction():
        recent = db.execute(
            f"SELECT count(*) AS n FROM dead_letters WHERE consumer_group = %s "
            f"AND failed_at > now() - interval '{DEAD_LETTER_WINDOW}'", (group_id,)).fetchone()["n"]
        if recent >= budget:
            raise RuntimeError(f"{recent} messages set aside in {DEAD_LETTER_WINDOW}; stopping instead of "
                               f"setting aside more (last: {reason})") from error
        producer.produce(DEAD_LETTER_TOPIC, key=msg.key(), value=msg.value(), headers={
            "source_topic": msg.topic(), "source_partition": str(msg.partition()),
            "source_offset": str(msg.offset()), "consumer_group": group_id, "error": reason})
        if producer.flush(10):
            raise KafkaException("dead letter not delivered")
        db.execute("""
            INSERT INTO dead_letters (consumer_group, topic, kafka_partition, kafka_offset, message_key, error, payload)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (consumer_group, topic, kafka_partition, kafka_offset) DO NOTHING""",
                   (group_id, msg.topic(), msg.partition(), msg.offset(),
                    text(msg.key()) if msg.key() is not None else None, text(reason), text(msg.value())))
    return reason


def handle(db, producer, group_id, msg, handler, logger):
    """Process one message in its own transaction, or set it aside if the message itself is the problem."""
    try:
        event = decode(msg)
        with db.transaction():   # a transaction per event avoids losing acknowledged rows
            handler(db, event)
        return True
    except permanent_errors() as error:
        reason = dead_letter(db, producer, group_id, msg, error)
        logger.warning("Set aside %s[%d]@%d: %s", msg.topic(), msg.partition(), msg.offset(), reason)
        return False


def consume(group_id, handler, topic=TOPIC):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logger = logging.getLogger(group_id)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    consumer = Consumer({
        "bootstrap.servers": BOOTSTRAP, "group.id": group_id,
        "auto.offset.reset": "earliest", "enable.auto.commit": False,
        "enable.auto.offset.store": False,
    })
    dead_letters = Producer({"bootstrap.servers": BOOTSTRAP, "enable.idempotence": True})
    consumer.subscribe([topic])
    count = 0
    try:
        with connect_db() as db:
            while running:
                msg = consumer.poll(1.0)
                if msg is None:
                    continue
                if msg.error():
                    raise KafkaException(msg.error())
                if handle(db, dead_letters, group_id, msg, handler, logger):
                    count += 1
                    if count % 24 == 0:
                        logger.info("Processed %d events", count)
                consumer.commit(message=msg, asynchronous=False)
    finally:
        consumer.close()
