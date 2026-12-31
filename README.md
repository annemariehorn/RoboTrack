# RoboTrack
### Real-time industrial robot monitoring, anomaly detection and ML fault diagnosis

**Live dashboard:** https://robotrack.annemariehorn.com · **Public API:** https://robotrack.annemariehorn.com/api/docs

![The RoboTrack dashboard: a lubrication-loss work order is open on ROBOT-04's elbow; clicking it opens the joint in Robot detail, where vibration stays within its expected range and the anomaly score stays flat while the fault classifier crosses its alert line](docs/demo.gif)

*Lubrication loss on ROBOT-04's elbow: the work order names the cause, the vibration model's score stays flat, and the fault classifier catches it.*

## Executive summary

**Problem.** Industrial robot joints usually show wear before they fail, but "normal" vibration shifts with speed and load, so fixed alarm limits either miss early wear or raise false alarms.

**What RoboTrack does.** It monitors 24 joints on four simulated six-axis robots, reading each one every two seconds. The readings stream through Apache Kafka to independent services. One stores them. Another scores them with two detectors: a load-adjusted vibration forecast with a cumulative score, and a machine-learning classifier that recognizes four fault types. A third opens maintenance work orders naming the likely cause and the action to take. Recorded data from a real robot arm also streams through the pipeline as a fifth, clearly labeled robot. A public read-only API and a live dashboard show the fleet, the work orders and any joint in detail.

**Results.** On a 24-hour held-out simulation, 262 of 264 faults opened a work order, 261 of them with the right cause, a median of 12 seconds after the fault began, with 5 false work orders a day. The live system holds up day after day: over December 24–30 its nightly checks counted 1,934 of 1,939 faults caught, the right cause 98.9–100% of the time each day, a median of 10–14 seconds to detect and 1–4 false work orders a day. In an [offline study on real robot data](docs/real-robot-data.md) (voraus-AD), the same approach, re-baselined with confirmed-normal cycles, caught 69% of faulty cycles at a 2.4% false-alarm rate (AUROC 0.957).

**How it's built.** Kafka (four topics), PostgreSQL 16, scikit-learn, FastAPI, Streamlit and Prefect, all in one Docker Compose file. GitHub Actions runs the unit tests and the whole stack on x86 and ARM before anything deploys. A single-core, 4 GB Oracle Cloud server pulls each tested commit and serves the site over HTTPS through Caddy. A nightly Prefect flow scores the live system and checks the day's data.

**Limits.** The four-robot fleet is simulated (only the fifth robot replays recorded real data), and the system runs on one Kafka broker and one database. It is a demonstration, not a certified safety or maintenance system. RoboTrack was first built for IDS 706 at Duke University.

## The story

A factory runs four six-axis robotic arms around the clock: one picks and places parts, one does precision assembly, one packages product and one moves material. Each arm has six motorized joints, and every joint reports its position, speed, torque, motor temperature, vibration and power draw every two seconds.

Robots rarely fail without warning. A wearing bearing vibrates a little more each day; an overloaded joint runs hot. Caught early, that is a scheduled part swap. Missed, it is an unplanned line stoppage. The difficulty is that "normal" vibration changes constantly with how fast and how hard each joint is working, so a fixed alarm threshold either misses early wear or raises false alarms all day.

## Architecture

```mermaid
flowchart TD
    Generator[24-joint telemetry simulator] --> Producer[Python Kafka producer]
    Producer -->|robot_id key| Kafka["Apache Kafka: robot-telemetry"]
    Kafka -->|robotrack-storage-v1| Storage[Storage consumer]
    Kafka -->|robotrack-analytics-v1| Analytics[Analytics consumer]
    Storage --> Raw[(robot_telemetry)]
    Analytics --> Derived[(robot_analytics)]
    Analytics -->|alert opened / updated / cleared| Alerts["Apache Kafka: robot-alerts"]
    Alerts -->|robotrack-maintenance-v1| Maintenance[Maintenance consumer]
    Maintenance --> Orders[(work_orders)]
    subgraph PostgreSQL
        Raw
        Derived
        Orders
        Nightly[(model_health_daily, data_quality_daily)]
    end
    Prefect[Prefect server, private] -->|00:30 UTC| Flow[Nightly flow: model health, data quality]
    Raw -.-> Flow
    Orders -.-> Flow
    Flow --> Nightly
    Retention[Retention service] -.->|prunes rows older than 14 days| Raw
    Retention -.-> Derived
    Retention -.-> Orders
    PostgreSQL -->|read-only user| API[FastAPI read-only API]
    API --> Dashboard[Streamlit dashboard]
    Dashboard --> Caddy[Caddy HTTPS proxy]
    API -->|/api| Caddy
    Caddy --> Viewer([robotrack.annemariehorn.com])
```

**Message key:** Each Kafka record is keyed by `robot_id` so events from a robot are assigned to the same partition and maintain relative order within that partition, preserving each joint's temporal sequence. Different robots may share a partition. The topic has four partitions; the storage and analytics consumers have different group IDs so both independently receive the full stream. The `robot-alerts` topic is keyed the same way, so each work order's updates arrive in order.

## Quick start

Requirements: Docker Engine/Desktop with Compose v2, a reasonably recent machine with at least 4 GB available RAM, and ports 8501, 8000 and 4200 available. On first start the real-robot replay downloads its 1.1 GB dataset once; set `REAL_DATA_SOURCE=off` in `.env` to skip it.

1. Clone the repository and enter the project directory.
2. Create a local environment file with unique secrets. Use URL-safe random passwords, not reused login credentials.

   ```bash
   cp .env.example .env
   # Edit .env and set POSTGRES_PASSWORD, POSTGRES_READER_PASSWORD and PREFECT_API_AUTH_STRING, or generate all three:
   python -c "import secrets; from pathlib import Path; p=Path('.env'); t=p.read_text(); new=lambda: secrets.token_hex(18); t=t.replace('POSTGRES_PASSWORD=','POSTGRES_PASSWORD='+new(),1).replace('POSTGRES_READER_PASSWORD=','POSTGRES_READER_PASSWORD='+new(),1); p.write_text(t.replace('PREFECT_API_AUTH_STRING=','PREFECT_API_AUTH_STRING=robotrack:'+new(),1))"
   ```

3. Start the entire pipeline with one command:

   ```bash
   docker compose up --build -d
   ```

4. Open **http://localhost:8501**. The dashboard updates itself every few seconds. The API and its interactive docs are at **http://localhost:8000/api/docs**. Prefect's UI is at **http://localhost:4200**; sign in with the `PREFECT_API_AUTH_STRING` value from `.env`. The vibration model warms up in about 50 seconds and the classifier in 2 minutes; the first simulated fault starts about 3 minutes after the producer, then one every few minutes at random. Its work order appears in the Maintenance section.

5. Check that every service is running and data is flowing (the last command watches both tables grow for five minutes):

   ```bash
   docker compose ps
   docker compose logs -f producer storage analytics maintenance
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
- Faults start at random times on random joints (about one every five minutes across the fleet, reproducible per seed) with random duration and severity:

  | Fault | Duration | Signature |
  |---|---|---|
  | Bearing wear | 100–220 s | vibration rises steadily, slight extra heat |
  | Lubrication loss | 120–260 s | motor heats up and torque creeps up from friction; little vibration |
  | Gear backlash | 80–180 s | vibration impacts whenever the joint reverses direction |
  | Overload | 30–80 s | torque and power jump, heat follows |

[docs/engineering-notes.md](docs/engineering-notes.md) explains the physics behind each fault, measures how each one shifts the classifier's features, and shows which features the classifier relies on. Model coefficients are illustrative assumptions, not manufacturer measurements. `simulated_fault` is ground truth: it is the training label for the classifier and is used to score work orders, but no model ever receives it as input.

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

### Database schema

Key columns of the four core tables. The nightly-report, real-robot and dead-letter tables, and every definition, constraint and index, are in [database/init.sql](database/init.sql).

```mermaid
erDiagram
    robot_telemetry ||--o| robot_analytics : "event_id: one derived row per reading"
    robot_analytics }o--o| work_orders : "readings of one alert"
    robot_telemetry {
        uuid event_id PK
        timestamptz timestamp
        text robot_id
        text joint_id
        uuid run_id
        bigint sample_index
        double torque_nm
        double motor_temperature_c
        double vibration_mm_s
        double power_w
        text simulated_fault "ground truth, never a model input"
        timestamptz ingested_at
    }
    robot_analytics {
        uuid event_id PK "same id as the raw reading"
        uuid run_id
        text robot_id
        text joint_id
        bigint sample_index
        double rolling_vibration_rms
        double anomaly_score
        boolean anomaly
        text ml_label
        double ml_smoothed
        boolean alert_active
        bigint alert_opened_sample
        timestamptz processed_at
    }
    work_orders {
        uuid id PK "from run, robot, joint, alert_opened_sample"
        bigint number UK "shown as WO-1001, WO-1002, ..."
        text robot_id
        text joint_id
        text status "open, resolved or closed"
        text cause
        double confidence
        text severity
        text recommended_action
        text simulated_fault
        bigint last_sample_index
    }
    pipeline_totals {
        smallint id PK "single row"
        bigint stored_telemetry
        bigint pruned_telemetry
        bigint pruned_analytics
    }
```

The relationships are logical rather than enforced with foreign keys. Each consumer writes its own table at its own pace, so a derived row can arrive before its raw reading, and the retention service prunes each table separately. A work order's ID is derived from the run, robot, joint and the sample where its alert opened, so it can always be traced back to the analytics rows that produced it.

## Reliability and stream processing

The producer enables idempotent Kafka delivery and checks acknowledgements. Every consumer group disables automatic offset commits. Each consumer commits its database transaction before acknowledging the Kafka record. Database primary keys make replayed event IDs safe to insert twice. This is at-least-once delivery with idempotent writes, not a claim of end-to-end exactly-once transport.

A message that can never be processed doesn't stop the stream. If it isn't valid JSON, is missing a field, has the wrong key or holds a value the database rejects, the consumer copies it to the `robot-dead-letters` topic, records it in `dead_letters` and moves on. The dashboard, `/api/pipeline` and the nightly data check all report how many were set aside. Outages are different: if PostgreSQL or Kafka is unreachable, the consumer stops and retries the same message after it restarts. If one consumer sets aside 20 messages within 10 minutes, the code is more likely at fault than the data, so it stops instead of setting aside the rest ([robotrack/consumer.py](robotrack/consumer.py)).

The analytics consumer retrieves up to 19 earlier measurements for the same run, robot and joint, then persists each new derived observation to `robot_analytics`:

- 20-sample rolling temperature mean
- 20-sample rolling torque mean
- 20-sample rolling RMS of reported vibration magnitudes
- Conditional vibration forecast, residual, cumulative anomaly score and alert flag
- Window features and the fault classifier's prediction (likely fault, confidence, smoothed fault probability)
- Alert state: an alert opens when either detector fires and clears after 40 seconds of normal readings

The primary key also makes analytics retry-safe. Model state is persisted alongside each event, so restarting a consumer does not erase its history. A new producer run receives a new UUID, starts fresh, and warms up independently. No dashboard calculation is required to generate these persisted outputs.

When an alert opens, continues or clears, the analytics consumer publishes it to `robot-alerts` and waits for Kafka's acknowledgement before committing its own offset, so no alert is lost. The maintenance consumer (third consumer group) turns alerts into rows of `work_orders`: likely cause (the fault class with the most classifier probability over the alert's life), confidence, severity, which detector found it, a recommended action, and the simulator's ground truth for scoring. Work order IDs derive from the alert and every update carries its sample index, so redelivered messages are skipped. An open work order is updated with every reading, so the retention service closes any that go 3 minutes without an update: analytics keeps alert state in memory, and an alert open during a restart never sends its "cleared" event. The dashboard shows these as interrupted.

## Dashboard

The Streamlit application reads everything through the [API](#read-only-api) and refreshes each section every few seconds using Streamlit fragments, in a light design that works on desktop and mobile. From top to bottom it shows:

- A header that stays at the top of the window, with links to each section, the joint being inspected, an alert label while any work order is open, and a *Live*, *Stale* or *Offline* status.
- The headline results of the 24-hour held-out test beside four live tiles: joints on alert, work orders in the last 24 hours (with a bar per hour), mean motor temperature and fleet power, each with its change over 5 minutes and a 30-minute trend.
- **Fleet**: what needs attention (open work orders, the latest nightly warnings, and work orders closed in the last 10 minutes, resolved or interrupted) and a card per robot with one status dot per joint. Normal is a filled dot, *watch* a ring (either detector past half its alert level), and an open alert a dot inside a ring, so status never depends on color alone. Clicking a row or card opens that robot and joint in Robot detail.
- **Maintenance**: the newest work orders, each with its cause, confidence, duration and whether the cause was right against the simulator's ground truth, and the last 7 days by cause.
- **Robot detail**: robot and time-window selectors, a banner for the joint's state (alert, recovering, normal, warming up or waiting), a **live robot view**, the joint's signals and both detectors. The robot view is a custom Streamlit component written in TypeScript ([dashboard/robot_view](dashboard/robot_view)): the arm is posed from its latest joint angles and animates between readings, and the list beside it shows every joint's temperature, mean torque and anomaly score. Clicking a joint on either selects it. The charts show motor temperature, vibration against the forecast (red while flagged), torque as a 20-second average, the cumulative anomaly score against its alarm level and the classifier's smoothed fault probability against its alert level, with a line marking when the alert opened. Expandable tables hold the latest derived results and raw readings.
- **Real robot**: the [live replay](#real-robot-data) of recorded cycles from a real robot arm: faults caught and false alarms over 24 hours, the latest cycle, and the last 40 cycles' scores against the alarm threshold.
- **Pipeline**: how a reading travels to the page, a system health panel judged from how fresh each table's data is (amber when a step falls behind, red when it stops), and the last seven nightly reports.
- Explicit starting, stale and data-unavailable states rather than invented readings.

The interface font is [Manrope](https://github.com/sharanda/manrope) (SIL Open Font License, see `dashboard/assets/`), bundled so visitors' browsers make no third-party requests.

The API's queries only scan the newest 30 seconds of each table for the live status cards. The event count is a running total kept in `pipeline_totals` (the storage consumer adds each new row in the same transaction as the insert; the retention service subtracts what it prunes), so it is read from one row instead of counting millions.

The robot view's compiled files (`dashboard/robot_view/frontend/dist`) are committed, so building the Docker image needs no Node.js. After editing its TypeScript, rebuild with `cd dashboard/robot_view/frontend && npm install && npm run build`.

## Read-only API

All the dashboard's data comes from a small [FastAPI](https://fastapi.tiangolo.com) service ([robotrack/api.py](robotrack/api.py)), which is also public at [robotrack.annemariehorn.com/api/docs](https://robotrack.annemariehorn.com/api/docs). The dashboard has no database credentials, so the page and the data layer can change, restart and scale separately. Every SQL query the dashboard needs lives in one place, [robotrack/readmodel.py](robotrack/readmodel.py).

| Endpoint | Returns |
|---|---|
| `GET /api/fleet` | Every joint's newest reading and model state, open work orders per robot, fleet totals, and the fleet minute by minute over the last 30 minutes |
| `GET /api/robots/{robot_id}?joint=J2&minutes=5` | One joint's readings and model results over the last 1–30 minutes, and every joint's latest state |
| `GET /api/work-orders` | The 30 newest work orders, 7-day totals and causes, and work orders opened per hour over the last day |
| `GET /api/nightly-checks` | The last 7 nightly model-health and data-quality reports |
| `GET /api/pipeline` | Throughput, how long a reading takes to reach each table, and messages set aside in the last 24 hours |
| `GET /api/real-robot` | The real-robot replay: its newest 40 cycles and how the detector did over the last 24 hours |
| `GET /api/health` | Whether live data is flowing: `ok`, `stale` (no new reading for 15 seconds, or `max_age` seconds if given) or `waiting` (no data yet) |

```bash
curl -s "https://robotrack.annemariehorn.com/api/robots/ROBOT-04?joint=J3&minutes=2"
```

- **Read-only, three ways.** The API only answers GET requests. It connects as `robotrack_reader`, a database user with SELECT and nothing else, whose sessions are read-only by default and whose queries stop after 5 seconds. The API service holds only that user's password, never the owner's. The pipeline services create the user at startup; if that fails they still start, and only the API reports that data is unavailable.
- **Typed responses.** Each endpoint declares its response schema, which drives the interactive docs and fixes the field names the dashboard relies on. Robot, joint and window are validated before any query runs.
- **One query per second, however many visitors.** Each answer is kept for one second and shared, so the database cost doesn't grow with the number of people watching.
- **Rate-limited for visitors.** Requests through the HTTPS proxy are limited per visitor address to bursts of 30, then 2 a second. The dashboard calls the API inside the server and isn't limited.

## Vibration anomaly model

The model is a causal load-adjusted EWMA predictor with one-sided CUSUM residual detection. For event t with measured vibration v, velocity magnitude u, and torque magnitude T:

```text
load_t = 0.008 * abs(u_t) + 0.005 * T_t
predicted_t = baseline_(t-1) + load_t
residual_t = v_t - predicted_t
score_t = min(15, max(0, score_(t-1) + (residual_t - 0.12) / 0.09))
```

It learns the baseline during the first 25 observations per joint (about 50 seconds at default cadence). Thereafter, the baseline updates by EWMA with alpha=0.15, except from readings more than 0.25 mm/s above the forecast or while the score is at the alert level, so a fault's extra vibration isn't learned as normal. The detector raises an alert at a cumulative score of 8. All model thresholds are simulation design assumptions. The current mechanical load is known, but current measured vibration is not used to form its own prediction.

## Machine learning: fault classifier

The vibration model answers "is something wrong?" but not "what?", and it cannot see faults that barely change vibration. A gradient-boosted tree classifier (scikit-learn `HistGradientBoostingClassifier`, [robotrack/models/fault_classifier.joblib](robotrack/models/fault_classifier.joblib), 0.6 MB) adds both.

- **Input:** 10 features from the joint's last 20 readings (40 seconds), computed by the same code live and offline ([robotrack/analytics.py](robotrack/analytics.py)): mean, recent mean and trend of the vibration forecast residual; vibration variability; extra vibration when the joint reverses direction versus when it moves fast; torque relative to the joint's learned normal; temperature above its learned normal and its trend; the cumulative anomaly score; and the joint number. Normal torque and temperature are slow per-joint baselines that only learn while the vibration model sees nothing unusual and the motor isn't heating faster than a healthy joint, so a slowly creeping fault isn't learned as normal ([engineering notes](docs/engineering-notes.md#a-lesson-adaptive-baselines-can-learn-a-slow-fault-as-normal)).
- **Output:** probabilities for normal, bearing wear, lubrication loss, gear backlash and overload, on every reading after a 2-minute warm-up.
- **Training:** `python -m scripts.train_classifier` replays 20 simulated hours (seeds 1–10) through the live analytics code, keeps 1 in 5 normal readings, and weights classes by frequency because faults are rare.
- **Alerting:** the fault probability is smoothed (EWMA, weight 0.2) and opens an alert at 85%. These two settings were tuned on seeds 901–903, which cut false work orders from about 330 to about 8 a day.
- **Live cost:** about 3 ms per reading.

### Evaluation

`python -m scripts.evaluate` replays 10 simulated hours on five seeds (911–915) that were used for neither training nor tuning, through exactly the code the live consumers run. It then runs a sixth held-out seed (916) for 24 hours, to catch problems that only build up over time. Both take about 12 minutes, and the results are stored in [docs/model-evaluation.json](docs/model-evaluation.json).

**The alert system as the maintenance team sees it** (vibration model + classifier → work orders):

| Fault | Faults | Caught by vibration model alone | Work order opened | Cause correct | Median time to work order |
|---|---:|---:|---:|---:|---:|
| Bearing wear | 26 | 25 | 26 | 26 | 20 s |
| Lubrication loss | 27 | 0 | 27 | 27 | 26 s |
| Gear backlash | 36 | 36 | 36 | 36 | 4 s |
| Overload | 35 | 35 | 35 | 35 | 2 s |
| **All** | **124** | **96** | **124** | **124** | **8 s** |

False work orders (opened when no fault was present): 1 in 10 hours, about 2 a day, against roughly 300 real faults a day at this simulation's accelerated rate.

**Over a full day** (seed 916, 24 hours):

| | Faults | Work order opened | Cause correct | Median time to work order | False work orders |
|---|---:|---:|---:|---:|---:|
| Whole run | 264 | 262 | 261 | 12 s | 5 |
| After the first 2 hours | 238 | 236 | 235 | 10 s | 5 |

The 24-hour run was added after the live nightly report showed lower accuracy than the 2-hour test. The cause was a bug that only built up over hours; [docs/engineering-notes.md](docs/engineering-notes.md) describes it and the fix.

**Reading by reading:**

| Metric | Result |
|---|---:|
| Classifier accuracy (5 classes) | 99.3% |
| Classifier macro F1 | 0.884 |
| Vibration model precision / recall | 93.0% / 57.4% |
| Vibration model false-positive rate | 0.08% |
| Forecast MAE (normal readings) | 0.054 mm/s |

The vibration model's reading-level recall is low by design now: it never fires on lubrication loss, and on gradual faults it fires only once vibration has clearly drifted. Per-reading classifier errors are mostly the first and last seconds of a fault, when its signature is still weak; votes over an alert's whole life smooth these out, which is why every work order's cause was right.

**Limitations:** these numbers come from the same simulator family the model was trained on, with four fault types whose signatures were designed to be distinguishable, so they say the pipeline works end to end, not how it would perform on a real robot. Real equipment would need labeled maintenance history, calibration per robot and evaluation on fault types the model has never seen.

### Real robot data

[docs/real-robot-data.md](docs/real-robot-data.md) applies the same approach to [voraus-AD](https://github.com/vorausrobotik/voraus-ad-dataset): 2,122 pick-and-place cycles from a real six-axis robot arm, 755 of them with one of 12 deliberately caused faults. Each cycle is reduced to 45 physical summaries, and the detector learns only from normal cycles.

- **Normal behavior moves between recording sessions.** A detector that knows only the first session flags 60% of later normal cycles. Re-baselining with confirmed-normal cycles from later sessions brings that down to 2.4%, while catching 69% of faults (AUROC 0.957).
- **The effort signal works on real hardware.** A miscalibrated motor is located on the right joint 96% of the time from motor effort alone.
- **It compares well with published work.** Under the dataset paper's own protocol, these simple summaries average 91.4% AUROC, against 93.6% for the paper's deep model and 87.4% for its best baseline.

The dataset is licensed CC BY-NC-SA 4.0, so it isn't stored here: `python -m scripts.real_robot_study` downloads it and reproduces every number in [docs/real-robot-results.json](docs/real-robot-results.json).

```mermaid
flowchart LR
    File[(voraus-AD file, in a Docker volume)] --> Producer[Real-data producer]
    Producer -->|one held-out cycle per message, at recorded pace| Topic["Kafka: real-robot-cycles"]
    Topic -->|robotrack-real-v1| Consumer[Real-data consumer: scores each cycle]
    Consumer --> Table[(real_robot_cycles)]
    Table --> API[Read-only API] --> Dashboard[Dashboard: Real robot panel]
```

**Live replay.** The same data also runs through the live pipeline as a fifth, clearly labeled robot ([robotrack/realdata.py](robotrack/realdata.py)). On first start, a producer downloads and verifies the file into a Docker volume, summarizes every cycle and fits the study's main detector (re-baselined, 45 summaries, Mahalanobis distance). It then replays the 966 held-out cycles to their own Kafka topic, `real-robot-cycles`, one cycle per message at its recorded pace (about 11 seconds), in a fresh random order on each pass. A consumer scores each cycle and stores the result in `real_robot_cycles`. The dashboard's **Real robot** panel and `GET /api/real-robot` show each cycle's score against the alarm threshold, what actually happened in the recording, the summary furthest from normal, and the share of faults caught and false alarms over the last 24 hours. No cycle on the page was used to fit the detector, and each is scored on its own, so the live rates converge to the study's (69% caught, 2.4% false alarms). The study and the replay share one module ([robotrack/voraus.py](robotrack/voraus.py)), so they summarize and score cycles identically; the dataset's labels travel with each cycle for scoring only and never reach the detector. Set `REAL_DATA_SOURCE=off` in `.env` to skip the download.

## Orchestration: nightly checks

A [Prefect](https://www.prefect.io) flow ([robotrack/flows.py](robotrack/flows.py)) runs every night at 00:30 UTC and scores the previous day. Kafka still handles everything live; Prefect handles the scheduled batch work around it.

- **Model health.** The live alert system is scored against the simulator's ground truth with the same rules as the [offline evaluation](#evaluation): a fault is caught if a work order opens on that joint while the fault is active or within 40 seconds after it, and any other work order is false. The results are faults, caught, right cause, median time to a work order and false work orders. On a 25-minute test run, this scoring matched `scripts.evaluate` exactly. Each restart of the live stack simulates a new fleet, from a seed never used for training or testing (the producer logs which), so the nightly score is a running held-out test. Setting `SIMULATION_SEED` replays one simulation exactly; CI uses 706.
- **Data quality.** Completeness against the expected reading rate, the longest silence on any joint, physically impossible values, duplicate readings, readings the analytics stage missed, messages set aside as dead letters, and how far each consumer lags behind Kafka.

Results go to `model_health_daily` and `data_quality_daily`, and the dashboard's **Nightly checks** panel shows the last seven days. Each check runs as a Prefect task with two retries. A day with a failed data check is saved, then the run is marked failed, so problems show in Prefect's run history rather than passing silently. On startup the flow catches up on any day of the past week without a report, for example after downtime.

Only work whose answer changes is scheduled. Retraining or re-evaluating on the fixed simulator would reproduce the same model and numbers every night. The telemetry regenerates itself, so a nightly backup would only protect work orders, and a copy on the same disk wouldn't survive a disk failure.

Prefect's server stores its own state in SQLite on a volume and requires the credential in `.env`. Its UI listens on the server itself only; [docs/deployment.md](docs/deployment.md#day-to-day) shows how to open it through an SSH tunnel. The checks' logic lives in [robotrack/health.py](robotrack/health.py), which has no Prefect dependency, so it is unit-tested directly.

## Design principles

How the project handles the concerns behind most data engineering decisions, with where each one shows up in the code.

- **Modularity.** Every service does one job: produce, store, analyze, raise work orders, prune or display. All four consumers share one consume loop ([robotrack/consumer.py](robotrack/consumer.py)), including its dead-letter handling, and differ only in the handler they pass in. The dashboard reads only through the API, which holds every read query in one module ([robotrack/readmodel.py](robotrack/readmodel.py)), and neither touches Kafka.
- **Reusability.** The feature code in [robotrack/analytics.py](robotrack/analytics.py) is the same function live, in training and in evaluation ([robotrack/replay.py](robotrack/replay.py)), so the classifier is never scored on features computed differently from the ones it was trained on. One `docker-compose.yml` runs locally, in CI and on the public server; the server adds only an HTTPS overlay.
- **Scalability.** A [scale test](docs/scale-test.md) on a 4-core runner kept up with 50 robots (150 readings per second, 12× today's load). At 100 robots one analytics consumer falls behind, because it scores and commits each reading one at a time; running four copies caught up. The live server has a single core, so there the whole machine would run out of CPU first, at an estimated 20 to 25 robots. Telemetry and alerts are keyed by `robot_id` across four partitions, so each consumer group can run up to four copies in parallel while every joint's readings stay in order. Adding the maintenance service later needed no change to the Kafka producer or the storage consumer, because each service reads under its own consumer group. The API shares each answer for a second, so more visitors don't mean more database queries. The limit: one Kafka broker and one PostgreSQL server, so growing much further would need more partitions and a replicated cluster.
- **Reliability.** Delivery is at-least-once with idempotent writes ([see above](#reliability-and-stream-processing)), and work order IDs are deterministic, so a replayed message never duplicates anything. A malformed message is set aside on a dead-letter topic instead of stopping its partition. Schema upgrades are idempotent and run under a database lock, so services starting together cannot collide ([robotrack/schema.py](robotrack/schema.py)). Containers restart on failure and wait for Kafka and PostgreSQL health checks. CI runs the whole stack on x86 and ARM before anything deploys.
- **Observability.** Every row records when it was written (`ingested_at`, `processed_at`), and the dashboard turns that into live throughput and delay per table. The status chip turns to *Stale* when new data stops arriving, instead of showing old numbers as current, and `/api/health` reports the same from outside. [scripts/verify_pipeline.py](scripts/verify_pipeline.py) checks a running stack end to end, and a [nightly flow](#orchestration-nightly-checks) scores the live system and checks the day's data. An outside monitor (UptimeRobot) checks `/api/health` every 5 minutes and emails the owner if the site is down or readings stop arriving, and a [GitHub workflow](.github/workflows/uptime.yml) runs the same check on demand ([details](docs/deployment.md#day-to-day)).
- **Data quality and governance.** The real-robot dataset's license (CC BY-NC-SA 4.0) is respected: it is downloaded into a Docker volume, never committed or built into an image, and the page and API credit it. Columns are typed, with checks such as non-negative torque, vibration and power, and a fixed set of work order statuses. The simulator's fault label is stored for scoring but kept out of every model input, and tests enforce this. Raw and derived data are kept for 14 days, with all-time totals preserved. The site and README label the data as simulated, and model results are versioned in [docs/model-evaluation.json](docs/model-evaluation.json).
- **Security.** Database passwords are generated on each machine and never committed. Only the HTTPS proxy is reachable from the internet, behind a firewall. Containers run as a non-root user. Prefect's API needs a generated credential, and its UI listens only on the server itself. The server pulls tested commits itself, so GitHub holds no deploy keys and the server accepts no inbound deploys. The dashboard has no database credentials; the API reads as a SELECT-only user with read-only sessions, accepts only GET requests and rate-limits visitors. The dashboard bundles its font, so visitors' browsers make no third-party requests (the API's docs page loads Swagger UI from a CDN).
- **Efficiency.** The 14-day event count is a running total rather than a count over millions of rows. Indexes match the dashboard's queries, including a partial index on open work orders, and live status cards scan only the newest 30 seconds. Retention deletes in batches of 5,000 rows. Limiting the classifier to one thread cut the analytics service from about half a CPU core to almost nothing. The whole stack, with two weeks of data, uses about 1.3–1.4 GB of memory on a single-core server; Prefect adds about 350 MB and is capped at 896 MB so it can never starve the pipeline. The API is capped at 192 MB. The real-robot replay prepares its data once in a child process (peak about 700 MB, then released) and then uses about 100 MB.

## Tests and demonstration

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.evaluate
```

The tests cover schema/identity, physics-inspired power consistency, simulated stream duration, random fault scheduling, rolling results, warm-up, sustained drift detection, the vibration baseline recovering after a fault, torque and temperature baselines holding while a motor heats up, exclusion of ground-truth labels from forecasts and classifier features, the alert state machine, work-order rules including redelivered messages, the saved model, a held-out simulation, the API (validation, read-only methods, shared answers, rate limits and response shapes), the real-robot replay (only held-out cycles are replayed, live scores match the offline study exactly, labels never reach the detector), setting aside malformed messages while outages still stop the consumer, the uptime check, a new simulation seed on each restart, and which services a deploy restarts. GitHub Actions additionally runs a real Docker Compose integration test and checks that both tables and joined event counts grow for at least five minutes.

### Recorded end-to-end run (December 5, 2026)

The first local integration run used actual Apache Kafka 3.9.1, PostgreSQL 16.2, both consumers and Streamlit 1.42.2. Both tables grew from 168 to 3,840 rows over **305.01 seconds** (3,672 new records in each table); every sampled checkpoint showed matching event IDs across the tables. The run ended with 76 flagged observations, and the Streamlit test harness confirmed five metrics and six charts without exceptions. See [the timestamped integration log](docs/integration-run.jsonl).

GitHub Actions repeats this on every push: it starts the Docker Compose stack, checks that both tables keep growing for 305 seconds, and renders the dashboard against the live tables. It also checks that the public-server configuration exposes only the HTTPS proxy, that the retention service is running, that the running event count matches the table, that the alerts topic, maintenance consumer and work orders table exist, and that the classifier is loaded and writing predictions. It runs the real-robot replay on a small synthetic stand-in with the same columns and checks that cycles flow through Kafka, are scored and reach the API. For the API, it checks that every endpoint serves live data and rejects writes, that the read-only database user can read but not write even in a read-write transaction, that neither the dashboard nor the API holds the owner's password, and that the real Caddyfile sends `/api` to the API, everything else to the dashboard, and rate-limits visitors. Finally, it sends four malformed messages and checks that each consumer sets them aside, none restarts, and readings keep arriving.

A separate [scale test](docs/scale-test.md) workflow runs on demand. It steps the simulated fleet from 4 robots up to 400 and records where the pipeline stops keeping up.

## Public deployment

The live dashboard runs on a small Linux server (x86 or ARM64; tested on both in CI) using the same `docker-compose.yml` as above, plus [deploy/vps/compose.vps.yml](deploy/vps/compose.vps.yml), which adds [Caddy](https://caddyserver.com/) as an HTTPS reverse proxy with an automatically renewed Let's Encrypt certificate. Caddy is the only service reachable from the internet: it sends `/api` to the API and everything else to the dashboard. Kafka, PostgreSQL and the API and Streamlit ports stay private, and a firewall allows only SSH, HTTP and HTTPS. Database passwords are generated on the server and never committed.

- **Always on:** every container restarts automatically, including after a server reboot.
- **Bounded storage:** a retention service prunes raw and derived rows older than 14 days (`RETENTION_DAYS`), so the stored-readings count in `/api/fleet` levels off at about 14 million. All-time pruned totals are kept in `pipeline_totals`. Kafka keeps 24 hours of messages, and container logs are size-capped.
- **Continuous deployment:** every 5 minutes the server asks GitHub for the newest commit on `main` whose tests passed and deploys it if it is new ([deploy/vps/update.sh](deploy/vps/update.sh)). It restarts only what changed: a dashboard change rebuilds just the dashboard and a change to the nightly checks just the Prefect flow, while the stream keeps running; documentation changes restart nothing. A deploy that fails partway (a registry or network outage during the build) is retried on the next run. No deployment keys are stored in GitHub, and the server accepts no inbound deploy connections.

Server setup is one command ([deploy/vps/setup.sh](deploy/vps/setup.sh)); step-by-step instructions are in [docs/deployment.md](docs/deployment.md).

## Project files

```text
robotrack/                Generator, Kafka producer, storage, analytics and maintenance consumers, alert logic, retention
robotrack/api.py         Public read-only API (FastAPI); its queries are in readmodel.py
robotrack/realdata.py    Live replay of real robot data (voraus-AD); shares robotrack/voraus.py with the study
robotrack/flows.py       Prefect flow: nightly model health and data quality (logic in health.py)
robotrack/models/        Trained fault classifier
database/init.sql        Typed PostgreSQL schema and indexes
dashboard/app.py         Streamlit application (styles in dashboard/style.css)
dashboard/robot_view/    Live robot view: TypeScript Streamlit component
dashboard/static/        Robot image and link-preview image (served by Streamlit)
dashboard/brand.py       Logo and wordmark (licensed, see Credits)
scripts/train_classifier.py  Train the fault classifier
scripts/evaluate.py      Reproducible evaluation on held-out seeds
scripts/fault_signatures.py  Fault signatures and feature importance for the engineering notes
scripts/real_robot_study.py  Offline study on real robot data (voraus-AD)
scripts/verify_pipeline.py  Checks a running stack end to end
scripts/scale_test.py    Steps the simulated fleet up to find where the pipeline falls behind
scripts/uptime_check.py  Checks the live site from outside (run by the uptime workflow)
tests/                   Unit tests
docker-compose.yml       Apache Kafka (4 topics), PostgreSQL, producers, consumers, retention, API, dashboard, Prefect
requirements-flows.txt   Prefect, installed only in the orchestration image
deploy/vps/              Public-server setup, HTTPS proxy and automatic deployment
docs/                    Engineering notes, real robot study, scale test, deployment guide and evaluation evidence
.github/workflows/       Unit and Docker Compose integration tests, on-demand scale test, uptime check
```

## Outcome and limitations

RoboTrack demonstrates a full event-driven path from simulated industrial joint readings, and recorded data from a real robot arm, to a public read-only API and monitoring interface, incorporating persisted real-time metrics, sequential anomaly detection, a machine-learning fault classifier and automatically maintained work orders. It runs continuously on a public HTTPS server with bounded storage, automatic deployment of tested commits, and a nightly Prefect flow that scores the live system against ground truth. It is still a small-scale single-broker system, not a high-availability architecture: one server failure takes the dashboard offline until it restarts.

## Credits and licenses

- **Logo.** The RoboTrack logo is based on a design licensed from [Vecteezy](https://www.vecteezy.com) under a Pro license. It is not available for reuse.
- **Font.** [Manrope](https://github.com/sharanda/manrope), SIL Open Font License ([dashboard/assets/Manrope-OFL.txt](dashboard/assets/Manrope-OFL.txt)).
- **Real robot data.** [voraus-AD](https://github.com/vorausrobotik/voraus-ad-dataset) (Brockmann, Rudolph, Rosenhahn and Wandt, 2024), CC BY-NC-SA 4.0. It is downloaded when needed and never stored in this repository.

## Next steps

- **Test on faults it wasn't trained on.** The classifier has seen all four fault types, and their signatures were designed to be distinguishable. A held-out fault type, such as a failing encoder, would show how it handles something new: ideally an alert with low confidence rather than a confident wrong cause.
- **Learn from technicians.** Let whoever closes a work order record what they found, so labels come from real repairs rather than from the simulator.
- **Score readings in batches.** The [scale test](docs/scale-test.md) found that one analytics consumer falls behind between 50 and 100 robots, because it scores and commits each reading on its own.
- **A fixed reference for each joint.** The baselines adapt so that each joint has its own normal. Comparing against a reference recorded at commissioning as well would catch wear too slow for any adaptive check.
- **High availability.** A replicated Kafka cluster and a standby database, so that one server failure doesn't take the site down.
