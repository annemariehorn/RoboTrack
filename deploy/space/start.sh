#!/usr/bin/env bash
# Start the whole RoboTrack pipeline in one container (Hugging Face Space).
# Order: PostgreSQL -> Streamlit -> Kafka -> topic -> consumers -> producer.
# Every long-running service is restarted automatically if it exits.
set -euo pipefail
cd "$(dirname "$0")/../.."

DATA_DIR=${DATA_DIR:-$HOME/data}
PGDATA=$DATA_DIR/postgres
KAFKA_DATA=$DATA_DIR/kafka
LOGS=$DATA_DIR/logs
KAFKA_HOME=${KAFKA_HOME:-/opt/kafka}
PORT=${PORT:-7860}
TOPIC=robot-telemetry
mkdir -p "$DATA_DIR" "$LOGS"
chmod 700 "$DATA_DIR"

log() { echo "[start] $*"; }

# A random database password is generated on first start and never leaves the container.
if [ -z "${POSTGRES_PASSWORD:-}" ]; then
  if [ ! -s "$DATA_DIR/.pg-password" ]; then
    (umask 077; python -c 'import secrets; print(secrets.token_hex(18))' > "$DATA_DIR/.pg-password")
  fi
  POSTGRES_PASSWORD=$(cat "$DATA_DIR/.pg-password")
fi
export POSTGRES_PASSWORD

supervise() {  # supervise NAME COMMAND...: run forever, prefix output with NAME
  local name=$1; shift
  while true; do
    log "starting $name"
    "$@" 2>&1 | sed -u "s/^/[$name] /" || true
    log "$name exited; restarting in 3 s"
    sleep 3
  done
}

# ---- PostgreSQL ------------------------------------------------------------
PGBIN=$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -n1)
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  log "initialising PostgreSQL"
  pwfile=$(mktemp)
  printf '%s' "$POSTGRES_PASSWORD" > "$pwfile"
  "$PGBIN/initdb" -D "$PGDATA" -U "$POSTGRES_USER" --auth=scram-sha-256 \
    --pwfile="$pwfile" -E UTF8 > "$LOGS/initdb.log"
  rm -f "$pwfile"
fi
"$PGBIN/pg_ctl" -D "$PGDATA" -l "$LOGS/postgres.log" -w -t 60 \
  -o "-c listen_addresses=127.0.0.1 -c port=${POSTGRES_PORT:-5432} -c unix_socket_directories=$DATA_DIR" start
export PGPASSWORD=$POSTGRES_PASSWORD
psql_admin() { "$PGBIN/psql" -h 127.0.0.1 -p "${POSTGRES_PORT:-5432}" -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -q "$@"; }
if [ -z "$(psql_admin -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$POSTGRES_DB'")" ]; then
  psql_admin -d postgres -c "CREATE DATABASE $POSTGRES_DB"
fi
psql_admin -d "$POSTGRES_DB" -f database/init.sql
unset PGPASSWORD
log "PostgreSQL ready"

stop_all() {
  log "shutting down"
  "$PGBIN/pg_ctl" -D "$PGDATA" -m fast stop || true
  kill 0 || true
}
trap stop_all TERM INT

# The dashboard starts early so the public URL answers while Kafka boots.
supervise dashboard streamlit run dashboard/app.py \
  --server.address=0.0.0.0 --server.port="$PORT" --server.headless=true &

# ---- Kafka (single KRaft broker + controller) --------------------------------
KAFKA_CONFIG=$DATA_DIR/kraft.properties
cat > "$KAFKA_CONFIG" <<EOF
process.roles=broker,controller
node.id=1
controller.quorum.voters=1@127.0.0.1:9093
listeners=PLAINTEXT://127.0.0.1:9092,CONTROLLER://127.0.0.1:9093
advertised.listeners=PLAINTEXT://127.0.0.1:9092
listener.security.protocol.map=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
controller.listener.names=CONTROLLER
inter.broker.listener.name=PLAINTEXT
log.dirs=$KAFKA_DATA
num.partitions=4
offsets.topic.replication.factor=1
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
group.initial.rebalance.delay.ms=0
auto.create.topics.enable=false
log.retention.hours=24
EOF
if [ ! -s "$KAFKA_DATA/meta.properties" ]; then
  log "formatting Kafka storage"
  "$KAFKA_HOME/bin/kafka-storage.sh" format -c "$KAFKA_CONFIG" \
    -t "$("$KAFKA_HOME/bin/kafka-storage.sh" random-uuid)" > "$LOGS/kafka-format.log"
fi
export KAFKA_HEAP_OPTS=${KAFKA_HEAP_OPTS:--Xms256m -Xmx512m}
export LOG_DIR=$LOGS/kafka  # Kafka's own log4j files
supervise kafka bash -c "\"$KAFKA_HOME/bin/kafka-server-start.sh\" \"$KAFKA_CONFIG\" > \"$LOGS/kafka.out\" 2>&1" &

log "waiting for Kafka"
until "$KAFKA_HOME/bin/kafka-topics.sh" --bootstrap-server 127.0.0.1:9092 --create --if-not-exists \
    --topic "$TOPIC" --partitions 4 --replication-factor 1 > "$LOGS/topic.log" 2>&1; do
  sleep 3
done
log "Kafka ready; topic $TOPIC exists"

# ---- Pipeline ----------------------------------------------------------------
supervise storage python -m robotrack.storage_consumer &
supervise analytics python -m robotrack.analytics_consumer &
supervise producer python -m robotrack.producer &
log "all services started"
wait
