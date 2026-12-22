"""Scale test: how many robots can the pipeline keep up with, and what gives first?

    docker compose up -d            # the stack, with .env as in the README (REAL_DATA_SOURCE=off is fine)
    python -m scripts.scale_test    # about 20 minutes; writes docs/scale-test-results.json

It steps the simulated fleet up (4, 25, 50, 100, 200, 400 robots, each with six joints reporting every 2 s) by
restarting the producer with ROBOT_COUNT. At each level it waits for the new run to settle, then measures for
LEVEL_SECONDS: how fast readings are produced and consumed by each consumer group, how the backlog (consumer
lag) changes, how long a reading takes to reach each table, CPU and memory per service, and database growth.
A level passes if every consumer keeps up (backlog not growing) and readings reach their tables within
5 seconds at the 95th percentile. Escalation stops after the first level that fails. At that level it then
scales the analytics consumer out to one instance per Kafka partition, to see whether more consumers in the
same group fix the bottleneck.

Run it on a machine you don't mind loading; CI runs it with .github/workflows/scale-test.yml. It never touches
a deployed server.
"""
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

LEVELS = [int(x) for x in os.getenv("SCALE_LEVELS", "4,25,50,100,200,400").split(",")]
SETTLE_SECONDS = int(os.getenv("SCALE_SETTLE_SECONDS", "45"))
LEVEL_SECONDS = int(os.getenv("SCALE_LEVEL_SECONDS", "150"))
SAMPLE_SECONDS = 15
MAX_P95_SECONDS = 5.0
PARTITIONS = 4
GROUPS = {"storage": "robotrack-storage-v1", "analytics": "robotrack-analytics-v1"}
SERVICES = ("producer", "storage", "analytics", "maintenance", "kafka", "postgres")
OUT = Path("docs/scale-test-results.json")


def sh(*args, env=None, check=True):
    return subprocess.run(args, capture_output=True, text=True, check=check,
                          env={**os.environ, **(env or {})}).stdout


def compose(*args, env=None, check=True):
    return sh("docker", "compose", *args, env=env, check=check)


def sql(query):
    out = compose("exec", "-T", "postgres", "psql", "-U", "robotrack", "-d", "robotrack", "-tAF", "|", "-c", query)
    return [line.split("|") for line in out.strip().splitlines() if line]


def kafka(tool, *args):
    return compose("exec", "-T", "kafka", f"/opt/kafka/bin/{tool}", "--bootstrap-server", "localhost:9092", *args)


def produced():
    """Total messages ever written to the telemetry topic (sum of partition end offsets)."""
    out = kafka("kafka-get-offsets.sh", "--topic", "robot-telemetry")
    return sum(int(line.rsplit(":", 1)[1]) for line in out.split() if line.count(":") == 2)


def consumed(group):
    """Committed offsets and lag summed over the group's partitions."""
    out = kafka("kafka-consumer-groups.sh", "--describe", "--group", group)
    offset = lag = 0
    for line in out.splitlines():
        cells = line.split()
        if len(cells) >= 6 and cells[1] == "robot-telemetry" and cells[3].isdigit():
            offset += int(cells[3])
            lag += int(cells[5]) if cells[5].isdigit() else 0
    return offset, lag


def latencies():
    """Seconds from a reading's creation to each table, for readings written in the last 30 seconds."""
    raw = sql("""SELECT percentile_cont(ARRAY[0.5, 0.95]) WITHIN GROUP (ORDER BY extract(epoch FROM ingested_at - timestamp))
                 FROM robot_telemetry WHERE ingested_at > now() - interval '30 seconds'""")
    derived = sql("""SELECT percentile_cont(ARRAY[0.5, 0.95]) WITHIN GROUP (ORDER BY extract(epoch FROM processed_at - timestamp))
                     FROM robot_analytics WHERE processed_at > now() - interval '30 seconds'""")
    parse = lambda rows: [float(x) for x in rows[0][0].strip("{}").split(",")] if rows and rows[0][0] else [None, None]
    return {"storage": parse(raw), "analytics": parse(derived)}


def table_bytes():
    rows = sql("SELECT pg_total_relation_size('robot_telemetry'), pg_total_relation_size('robot_analytics')")
    return int(rows[0][0]) + int(rows[0][1])


def stats():
    """CPU (% of one core) and memory (MiB) per container."""
    out = sh("docker", "stats", "--no-stream", "--format", "{{json .}}")
    result = {}
    for line in out.splitlines():
        s = json.loads(line)
        m = re.match(r"\w+-(.+)-\d+$", s["Name"])
        if not m or m.group(1) not in SERVICES:
            continue
        mem = re.match(r"([\d.]+)\s*([KMG]i?B|kB|B)", s["MemUsage"])
        scale = {"B": 1 / 2**20, "KiB": 1 / 1024, "kB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1,
                 "GiB": 1024, "GB": 1024}.get(mem.group(2), 0) if mem else 0
        entry = result.setdefault(m.group(1), {"cpu": 0.0, "mem": 0.0})
        entry["cpu"] += float(s["CPUPerc"].rstrip("%"))
        entry["mem"] += float(mem.group(1)) * scale if mem else 0
    return result


def measure(robots, analytics_instances=1):
    expected = robots * 6 / 2
    print(f"\n{robots} robots ({expected:.0f} readings/s), {analytics_instances} analytics consumer(s)", flush=True)
    time.sleep(SETTLE_SECONDS)
    t0, p0, c0, b0 = time.monotonic(), produced(), {k: consumed(g) for k, g in GROUPS.items()}, table_bytes()
    samples = []
    while time.monotonic() - t0 < LEVEL_SECONDS:
        time.sleep(SAMPLE_SECONDS)
        samples.append(stats())
    t1, p1, c1, b1 = time.monotonic(), produced(), {k: consumed(g) for k, g in GROUPS.items()}, table_bytes()
    elapsed, lat = t1 - t0, latencies()
    level = {"robots": robots, "analytics_instances": analytics_instances, "expected_per_s": expected,
             "produced_per_s": (p1 - p0) / elapsed, "seconds": round(elapsed), "groups": {},
             "bytes_per_reading": (b1 - b0) / max(1, p1 - p0)}
    for name in GROUPS:
        rate = (c1[name][0] - c0[name][0]) / elapsed
        growth = (c1[name][1] - c0[name][1]) / elapsed
        p50, p95 = lat[name]
        keeps_up = growth < 0.02 * level["produced_per_s"] + 1 and p95 is not None and p95 <= MAX_P95_SECONDS
        draining = growth < -1   # consuming faster than readings arrive, working off an earlier backlog
        level["groups"][name] = {"consumed_per_s": rate, "lag_start": c0[name][1], "lag_end": c1[name][1],
                                 "lag_growth_per_s": growth, "p50_seconds": p50, "p95_seconds": p95,
                                 "keeps_up": keeps_up, "draining": draining}
        verdict = "keeps up" if keeps_up else "draining backlog" if draining else "FALLS BEHIND"
        print(f"  {name:9s} {rate:7.1f}/s  backlog {c0[name][1]:>7,} -> {c1[name][1]:>7,}  "
              f"p50 {p50 if p50 is None else round(p50, 2)} s  p95 {p95 if p95 is None else round(p95, 2)} s  "
              f"{verdict}", flush=True)
    level["services"] = {s: {"cpu_percent": statistics.mean(x[s]["cpu"] for x in samples if s in x),
                             "mem_mib": max(x[s]["mem"] for x in samples if s in x)}
                         for s in SERVICES if any(s in x for x in samples)}
    level["passed"] = all(g["keeps_up"] for g in level["groups"].values())
    level["recovering"] = all(g["keeps_up"] or g["draining"] for g in level["groups"].values())
    for s, v in level["services"].items():
        print(f"  {s:11s} CPU {v['cpu_percent']:6.1f}%  memory {v['mem_mib']:6.0f} MiB", flush=True)
    return level


def set_fleet(robots):
    compose("up", "-d", "--no-deps", "--force-recreate", "producer", env={"ROBOT_COUNT": str(robots)})


def main():
    results = {"started": datetime.now(timezone.utc).isoformat(), "machine": machine(), "levels": []}
    for robots in LEVELS:
        set_fleet(robots)
        level = measure(robots)
        results["levels"].append(level)
        if not level["passed"]:
            compose("up", "-d", "--no-deps", "--no-recreate", "--scale", f"analytics={PARTITIONS}", "analytics")
            results["levels"].append(measure(robots, analytics_instances=PARTITIONS))
            break
    results["finished"] = datetime.now(timezone.utc).isoformat()
    OUT.write_text(json.dumps(results, indent=2) + "\n")
    print(f"\nSaved {OUT}")
    return 0


def machine():
    cpus = os.cpu_count()
    try:
        mem = int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1]) // 1024
    except Exception:
        mem = None
    return {"cpus": cpus, "memory_mib": mem, "arch": os.uname().machine}


if __name__ == "__main__":
    sys.exit(main())
