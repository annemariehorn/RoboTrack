# RoboTrack
### Real-time industrial robot monitoring and sequential anomaly detection

**Live dashboard:** https://robotrack.annemariehorn.com

RoboTrack is an end-to-end data engineering project for IDS 706 at Duke University. It models joint-level telemetry from four industrial robotic arms, streams each measurement through Apache Kafka, stores raw and derived measurements in PostgreSQL, and presents live fleet diagnostics through Streamlit.

The engineering use case is condition monitoring: an engineer can see how joint motion, mechanical load, temperature and vibration evolve and identify sustained abnormal vibration. All readings are synthetic; this is a demonstration, not a certified safety or maintenance system.

## The story

A factory runs four six-axis robotic arms around the clock: one picks and places parts, one does precision assembly, one packages product and one moves material. Each arm has six motorized joints, and every joint reports its position, speed, torque, motor temperature, vibration and power draw every two seconds.

Robots rarely fail without warning. A wearing bearing vibrates a little more each day; an overloaded joint runs hot. Caught early, that is a scheduled part swap. Missed, it is an unplanned line stoppage. The difficulty is that "normal" vibration changes constantly with how fast and how hard each joint is working, so a fixed alarm threshold either misses early wear or raises false alarms all day.

RoboTrack treats every joint reading as an event. Readings flow through Kafka so that independent services (one that archives raw telemetry, one that computes health metrics and anomaly scores) each read the full stream at their own pace without slowing the robots' data down. A live dashboard shows maintenance engineers the fleet at a glance and lets them drill into any joint. In the simulation, ROBOT-03's shoulder joint (J2) develops a bearing fault every six minutes and ROBOT-04's elbow (J3) is briefly overloaded; the sequential model flags both within seconds while ignoring normal changes in load.

## Architecture

```mermaid
flowchart TD
    Generator[24-joint telemetry simulator] --> Producer[Python Kafka producer]
    Producer -->|robot_id key| Kafka["Apache Kafka: robot-telemetry"]
    Kafka -->|robotrack-storage-v1| Storage[Storage consumer]
    Kafka -->|robotrack-analytics-v1| Analytics[Analytics consumer]
    Storage --> Raw[(robot_telemetry)]
    Analytics --> Derived[(robot_analytics)]
    subgraph PostgreSQL
        Raw
        Derived
    end
    Retention[Retention service] -.->|prunes rows older than 14 days| Raw
    Retention -.-> Derived
    Raw --> Dashboard[Streamlit dashboard]
    Derived --> Dashboard
    Dashboard --> Caddy[Caddy HTTPS proxy]
    Caddy --> Viewer([robotrack.annemariehorn.com])
```

**Message key:** Each Kafka record is keyed by `robot_id` so events from a robot are assigned to the same partition and maintain relative order within that partition, preserving each joint's temporal sequence. Different robots may share a partition. The topic has four partitions; the two consumers have different group IDs so both independently receive the full stream.

## Quick start

Requirements: Docker Engine/Desktop with Compose v2, a reasonably recent machine with at least 4 GB available RAM, and port 8501 available.

1. Clone the repository and enter the project directory.
2. Create a local environment file with a unique password. Use a URL-safe random password, not a reused login credential.

   ```bash
   cp .env.example .env
   # Edit .env and set POSTGRES_PASSWORD, or generate it:
   python -c "import secrets; from pathlib import Path; p=Path('.env'); p.write_text(p.read_text().replace('POSTGRES_PASSWORD=','POSTGRES_PASSWORD='+secrets.token_hex(18),1))"
   ```

3. Start the entire pipeline with one command:

   ```bash
   docker compose up --build -d
   ```

4. Open **http://localhost:8501**. The dashboard begins updating automatically each two seconds. Wait approximately 50 seconds for model warm-up and 72–156 seconds after a fresh producer starts to observe the first simulated bearing fault (ROBOT-03 / J2).

5. Verify the services and five-minute streaming requirement:

   ```bash
   docker compose ps
   docker compose logs -f producer storage analytics
   # In a separate terminal:
   docker compose exec -T analytics python -m scripts.verify_pipeline --seconds 305
   ```

6. Stop services without deleting database state:

   ```bash
   docker compose down
   ```

Kafka and PostgreSQL use named volumes. Keep them for resume/restart behavior; `docker compose down -v` **permanently removes the local stream/database test data**, so use it only if you deliberately want a fresh demonstration.

## Data source

The Python generator represents four hypothetical six-axis robots, one each for pick-and-place, precision assembly, packaging and material handling. It emits a synchronized batch of 24 events every two seconds (approximately 12 events/s, roughly 3,600 in five minutes), continuing indefinitely until stopped.

The simulation is physics-inspired rather than uniform random sampling:

- Angular motion follows a periodic trajectory; angular velocity is its analytical derivative.
- Mechanical torque depends on task load, joint torque scale and motion phase.
- Power is approximated using an 8 W idle term plus torque × absolute angular speed in rad/s divided by a nominal efficiency of 0.86.
- Motor temperature evolves with first-order lag toward a load-dependent steady state.
- Vibration depends on magnitude of velocity and torque, with autocorrelated sensor noise.
- A recurring six-minute test scenario includes a gradual bearing-degradation event and a shorter overload.

Model coefficients are illustrative assumptions, not manufacturer measurements. `simulated_fault` is ground truth for evaluation only and is not consumed as a predictive feature.

### Event schema

Each event is stored in its own typed column in `robot_telemetry`. The database adds `ingested_at` for ingestion observability.

| Field | Type | Meaning |
|---|---|---|
| event_id | UUID | Unique event identity |
| timestamp | TIMESTAMPTZ | UTC sample time |
| robot_id | TEXT | Robot identifier |
| joint_id | TEXT | J1–J6 |
| task_type | TEXT | Manufacturing operation |
| sample_index | BIGINT | Monotonic sample index within the run |
| run_id | UUID | Producer session identity |
| position_deg | DOUBLE PRECISION | Angular joint position, degrees |
| velocity_deg_s | DOUBLE PRECISION | Signed angular velocity, degrees/s |
| torque_nm | DOUBLE PRECISION | Nonnegative torque magnitude, N·m |
| motor_temperature_c | DOUBLE PRECISION | Motor temperature, °C |
| vibration_mm_s | DOUBLE PRECISION | Vibration magnitude, mm/s |
| power_w | DOUBLE PRECISION | Estimated power draw, W |
| operating_status | TEXT | Active operating state |
| simulated_fault | TEXT | Injected scenario label |

## Reliability and stream processing

The producer enables idempotent Kafka delivery and checks acknowledgements. Both consumer groups disable automatic offset commits. Each consumer commits its database transaction before acknowledging the Kafka record. Database primary keys make replayed event IDs safe to insert twice. This is at-least-once delivery with idempotent writes, not a claim of end-to-end exactly-once transport.

The analytics consumer retrieves up to 19 earlier measurements for the same run, robot and joint, then persists each new derived observation to `robot_analytics`:

- 20-sample rolling temperature mean
- 20-sample rolling torque mean
- 20-sample rolling RMS of reported vibration magnitudes
- Conditional vibration forecast, residual, cumulative anomaly score and alert flag

The primary key also makes analytics retry-safe. Model state is persisted alongside each event, so restarting a consumer does not erase its history. A new producer run receives a new UUID, starts fresh, and warms up independently. No dashboard calculation is required to generate these persisted outputs.

## Dashboard

The database-backed Streamlit application refreshes automatically every two seconds using Streamlit fragments, in a dark, single-accent design that works on desktop and mobile. It displays:

- A banner with a rendered image of the robot cell and a live callout for ROBOT-01's shoulder joint.
- Five summary numbers with short-term trends: events in the last 14 days (plus events in the last minute), active robots, fleet power, mean motor temperature, and flagged joints.
- Four clickable robot status cards (Normal, Calibrating, Anomaly or Stale) with temperature, power and reporting joints. Clicking a card opens that robot below.
- A **live robot view**: the selected arm drawn in 2D and posed from its latest joint angles, with each joint ringed by its anomaly status (green, amber when the score is rising, pulsing red when flagged). Clicking a joint selects it for the charts. It is a custom Streamlit component written in TypeScript ([dashboard/robot_view](dashboard/robot_view)), animating between readings in the browser.
- Pill selectors for robot, joint and time window.
- Six charts: motor temperature with rolling mean, joint position, torque by joint, vibration (10-second means) with rolling RMS, predicted versus observed vibration, and the cumulative anomaly score against its alert threshold.
- Expandable tables of the latest persisted derived results and raw readings.
- An animated pipeline diagram with live throughput and how long a reading takes to reach the raw and derived tables.
- Explicit stale-data and database-unavailable states rather than invented readings.

The interface font is [Manrope](https://github.com/sharanda/manrope) (SIL Open Font License, see `dashboard/assets/`), bundled so visitors' browsers make no third-party requests.

Dashboard queries only scan the newest 30 seconds of each table for the live status cards. The event count is a running total kept in `pipeline_totals` (the storage consumer adds each new row in the same transaction as the insert; the retention service subtracts what it prunes), so it is read from one row instead of counting millions.

The robot view's compiled files (`dashboard/robot_view/frontend/dist`) are committed, so building the Docker image needs no Node.js. After editing its TypeScript, rebuild with `cd dashboard/robot_view/frontend && npm install && npm run build`.

## Sequential modeling extension

The model is a causal load-adjusted EWMA predictor with one-sided CUSUM residual detection. For event t with measured vibration v, velocity magnitude u, and torque magnitude T:

```text
load_t = 0.008 * abs(u_t) + 0.005 * T_t
predicted_t = baseline_(t-1) + load_t
residual_t = v_t - predicted_t
score_t = min(15, max(0, score_(t-1) + (residual_t - 0.12) / 0.09))
```

It learns the baseline during the first 25 observations per joint (about 50 seconds at default cadence). Thereafter, baseline updates use EWMA with alpha=0.15 only when the residual and score are not suspicious. The detector raises an alert at a cumulative score of 8. All model thresholds are simulation design assumptions. The current mechanical load is known, but current measured vibration is not used to form its own prediction.

### Evaluation

Run `python -m scripts.evaluate` to reproduce the evaluation. We use five seeds separate from the default demonstration seed, two six-minute cycles per seed, and exclude each joint's warm-up window.

| Metric | Result |
|---|---:|
| Evaluated joint readings | 40,200 |
| Precision | 86.94% |
| Recall | 94.52% |
| False-positive rate | 0.22% |
| MAE (all evaluated readings) | 0.0780 mm/s |
| MAE (normal readings only) | 0.0539 mm/s |
| Detected fault episodes | 20 / 20 |
| Mean detection delay | 3.4 seconds |

Results are stored in [docs/model-evaluation.json](docs/model-evaluation.json). The false positives include alert persistence after a fault resolves, which is consistent with the CUSUM design. Although these results demonstrate detection of known synthetic faults, the evaluation uses the same hypothetical simulator family and fixed fault patterns. It is not an unbiased estimate of real-world equipment failure performance; real sensor calibration and validation are future work.

## Tests and demonstration

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.evaluate
```

The tests cover schema/identity, physics-inspired power consistency, simulated stream duration, rolling results, warm-up, sustained drift detection, exclusion of ground-truth labels from forecasts, and which services a deploy restarts. GitHub Actions additionally runs a real Docker Compose integration test and checks that both tables and joined event counts grow for at least five minutes.

### Recorded end-to-end run (December 5, 2026)

The first local integration run used actual Apache Kafka 3.9.1, PostgreSQL 16.2, both consumers and Streamlit 1.42.2. Both tables grew from 168 to 3,840 rows over **305.01 seconds** (3,672 new records in each table); every sampled checkpoint showed matching event IDs across the tables. The run ended with 76 flagged observations, and the Streamlit test harness confirmed five metrics and six charts without exceptions. See [the timestamped integration log](docs/integration-run.jsonl).

GitHub Actions repeats this on every push: it starts the Docker Compose stack, checks that both tables keep growing for 305 seconds, and renders the dashboard against the live tables. It also checks that the public-server configuration exposes only the HTTPS proxy, that the retention service is running and that the running event count matches the table.

## Public deployment

The live dashboard runs on a small Linux server (x86 or ARM64; tested on both in CI) using the same `docker-compose.yml` as above, plus [deploy/vps/compose.vps.yml](deploy/vps/compose.vps.yml), which adds [Caddy](https://caddyserver.com/) as an HTTPS reverse proxy with an automatically renewed Let's Encrypt certificate. Caddy is the only service reachable from the internet; Kafka, PostgreSQL and the Streamlit port stay private, and a firewall allows only SSH, HTTP and HTTPS. The database password is generated on the server and never committed.

- **Always on:** every container restarts automatically, including after a server reboot.
- **Bounded storage:** a retention service prunes raw and derived rows older than 14 days (`RETENTION_DAYS`), so the dashboard's *Events, last 14 days* figure levels off at about 14 million. All-time pruned totals are kept in `pipeline_totals`. Kafka keeps 24 hours of messages, and container logs are size-capped.
- **Continuous deployment:** every 5 minutes the server asks GitHub for the newest commit on `main` whose tests passed and deploys it if it is new ([deploy/vps/update.sh](deploy/vps/update.sh)). It restarts only what changed: a dashboard-only change rebuilds just the dashboard while the stream keeps running, and documentation changes restart nothing. No deployment keys are stored in GitHub, and the server accepts no inbound deploy connections.

Server setup is one command ([deploy/vps/setup.sh](deploy/vps/setup.sh)); step-by-step instructions are in [docs/deployment.md](docs/deployment.md).

## Project files

```text
robotrack/                Generator, Kafka producer, two consumers, analytics model, retention
database/init.sql        Typed PostgreSQL schema and indexes
dashboard/app.py         Streamlit application
dashboard/robot_view/    Live robot view: TypeScript Streamlit component
dashboard/static/        Banner image (served by Streamlit)
scripts/evaluate.py      Reproducible model evaluation
scripts/verify_pipeline.py  Five-minute integration verification
tests/                   Unit tests
docker-compose.yml       Apache Kafka, PostgreSQL, producer, consumers, dashboard
deploy/vps/              Public-server setup, HTTPS proxy and automatic deployment
docs/                    Deployment and evaluation evidence
.github/workflows/       Unit and Docker Compose integration tests
```

## Outcome and limitations

RoboTrack demonstrates a full event-driven path from synthetic industrial joint readings to a database-backed monitoring interface, incorporating persisted real-time metrics and sequential anomaly detection. It runs continuously on a public HTTPS server with bounded storage and automatic deployment of tested commits. It is still a small-scale single-broker system, not a high-availability architecture: one server failure takes the dashboard offline until it restarts. Solid next steps include calibration with real vibration data, supervised evaluation on previously unseen fault regimes, uptime monitoring and a replicated Kafka cluster.
