# Scale test

How many robots can the pipeline keep up with, and what gives first? [scripts/scale_test.py](../scripts/scale_test.py) runs the full Docker Compose stack and steps the simulated fleet up, measuring each step for 2.5 minutes. It runs in its own GitHub Actions workflow ([scale-test.yml](../.github/workflows/scale-test.yml)), never on the live server. The results below are from [run 51136154178](https://github.com/annemariehorn/RoboTrack/actions/runs/51136154178) on December 22, 2026.

## Setup

- **Load.** Each robot has six joints, each reporting every 2 seconds, so N robots send 3N readings per second. The live site runs 4 robots (12 readings/s). The test steps through 4, 25, 50, 100, 200 and 400 robots by restarting the producer with `ROBOT_COUNT`; extra robots repeat the four standard tasks. Fault onsets stay at an average of one every five minutes across the fleet, so the alert path is not scaled.
- **Machine.** A GitHub `ubuntu-24.04-arm` runner: 4 vCPUs and 16 GB. The live server is ARM too, but has 1 OCPU and 4 GB.
- **Pass rule.** A step passes when, for both the storage and analytics consumers, the Kafka backlog doesn't grow and 95% of readings reach their table within 5 seconds of being created. The test stops at the first step that fails. It then runs that step again with four analytics consumers, one per Kafka partition.
- **Not included.** The real-robot replay was off, since it doesn't grow with the fleet. CPU is the average of `docker stats` samples taken every 15 seconds, as a percentage of one core. Memory is the highest sample.

## Results

| Robots | Readings/s | Storage p95 | Analytics consumers | Analytics rate | Analytics backlog | Analytics p95 | Result |
|---:|---:|---:|---:|---:|---:|---:|---|
| 4 | 12 | 0.06 s | 1 | 12/s | 0 → 0 | 0.14 s | keeps up |
| 25 | 75 | 0.22 s | 1 | 75/s | 0 → 138 | 0.77 s | keeps up |
| 50 | 150 | 0.46 s | 1 | 150/s | 10 → 152 | 1.5 s | keeps up |
| 100 | 300 | 0.91 s | 1 | 190/s | 5,388 → 23,508 | 78 s | **falls behind** |
| 100 | 300 | 1.7 s | 4 | 378/s | 12,894 → 486 | 1.2 s | catches up |

A backlog of a few hundred readings at 25 and 50 robots is about one second of data in flight between polls; it rose and fell rather than building up.

CPU (% of one core) and peak memory per service:

| Robots | Analytics consumers | Analytics | Kafka | PostgreSQL | Storage | Producer | Total CPU | Analytics memory |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 1 | 5% | 4% | 2% | 0.5% | 0.1% | 13% | 126 MiB |
| 25 | 1 | 33% | 29% | 11% | 4% | 0.2% | 77% | 127 MiB |
| 50 | 1 | 64% | 29% | 18% | 9% | 0.4% | 119% | 127 MiB |
| 100 | 1 | 81% | 32% | 22% | 16% | 1.3% | 152% | 144 MiB |
| 100 | 4 | 165% | 19% | 35% | 17% | 0.7% | 237% | 524 MiB (all four) |

Kafka stayed under 480 MiB and PostgreSQL under 180 MiB throughout. Since the test stopped at 100 robots, 200 and 400 were not run.

## What gives first, and why

**The analytics consumer.** One copy handles about 190 readings per second, so it falls behind somewhere between 50 and 100 robots. Storage kept up at 300 readings per second using 16% of a core.

The gap comes from how much work each reading costs and that it is done one reading at a time. For every reading, analytics:

1. checks whether the reading was already processed;
2. reads the joint's last 19 results;
3. runs the classifier on that single reading;
4. writes the result in its own transaction;
5. waits for Kafka to confirm the offset before taking the next message.

In a local benchmark without Kafka, steps 1–4 took about 2.9 ms per reading, two-thirds of it the classifier call (about 2 ms). In the full stack it works out to about 5.3 ms per reading, at 81% of a core. That suggests about a fifth of the time is spent waiting on network round trips, mostly the per-message offset commit, rather than computing.

**Scaling out works.** Readings are keyed by robot, so the four partitions split the fleet between up to four analytics consumers, and every joint's readings still arrive in order. With four copies, analytics processed 378 readings per second: it drained a 12,900-reading backlog to under 500 within the 2.5-minute window, and readings were back to reaching their table within about a second. Each copy needs its own CPU and about 130 MiB.

## What this means for the live server

The live server runs the same services plus the dashboard, the API, Prefect and the real-robot replay, on one OCPU. At 50 robots, the pipeline alone used 1.2 cores of the runner. So **on the current server the whole machine's CPU runs out before the analytics design limit does**. A rough estimate is a ceiling of about 20 to 25 robots there; this was not measured on the server itself. Today's 4 robots use about 13% of a core.

To go further, roughly in order of effort:

- **Score readings in batches.** Scoring 300 readings in one classifier call takes about 4 ms, against 1.8 ms for a single reading. Taking a batch of messages from Kafka, scoring them together and writing them in one transaction would remove most of the per-reading cost.
- **Commit offsets per batch.** Committing after each batch rather than after each message keeps at-least-once delivery, because a reading is only committed after its result is stored. Duplicates after a crash are already skipped by `ON CONFLICT DO NOTHING` and the "already processed" check.
- **More consumers.** Up to four copies today, with more cores. Beyond that, the topic needs more partitions. That changes which partition each robot maps to, so it is best done at a deploy boundary.
- **A bigger cluster.** Past a single broker and database server, the next limits would be a replicated Kafka cluster and PostgreSQL write capacity. At 300 readings per second, the raw and derived tables grow by about 26 million rows a day each, so the 14-day retention window would need revisiting too.

## Run it yourself

From the **Actions** tab, open **Scale test** and choose **Run workflow**. Each run's summary page shows the results table, and `scale-test-results.json` and the services' logs are attached to the run.

To run it on your own machine, start the stack and then run the script, which takes about 25 minutes:

```bash
docker compose up -d
python -m scripts.scale_test
```

`SCALE_LEVELS`, `SCALE_SETTLE_SECONDS` and `SCALE_LEVEL_SECONDS` change the steps and timing. Don't run it against a deployed server: it restarts the producer with a larger fleet and scales the analytics consumer.
