"""voraus-AD real robot data: download, per-cycle summaries and the anomaly detector.

Shared by the offline study (scripts/real_robot_study.py) and the live replay (robotrack/realdata.py), so both
summarise cycles and score them in exactly the same way. The dataset (CC BY-NC-SA 4.0) is never stored in this
repository; download() fetches the authors' file and verifies it.
"""
import urllib.request

import numpy as np
import pandas as pd

URL = "https://media.vorausrobotik.com/voraus-ad-dataset-100hz.parquet"
SIZE = 1_115_942_833                      # bytes, as served on 2026-12-20

TRAIN_VARIANT = 72                        # PRE_A: normal cycles recorded before any faults (official training set)
SESSIONS = {73: "PRE_B", 74: "BETWEEN_A", 75: "BETWEEN_B", 76: "BETWEEN_C"}  # later normal sessions
FAULTS = {0: "Axis friction", 1: "Extra axis weight", 2: "Collision: foam", 3: "Collision: cable",
          4: "Collision: carton", 5: "Misgrip (gripper off)", 6: "Losing the can", 7: "Can weight varies",
          8: "Cable tied to arm", 9: "Invalid grip position", 10: "Motor miscommutation", 11: "Unstable platform"}
NORMAL = 12
MOVING = 0.05                             # rad/s: a joint counts as moving above this speed
JOINT_SIGNALS = ["motor_torque", "torque_sensor_a", "computed_torque", "joint_velocity", "power_motor_el",
                 "power_motor_mech", "motor_id", "target_position", "joint_position"]
UPFRONT = ("effort", "unexplained", "drive_friction", "elec_loss", "id_current", "vibration", "tracking_err")
ADDED_LATER = ("unexplained_signed", "unexplained_peak", "impact", "tracking_peak")


def download(path):
    """Download (resuming if partial) and verify the dataset file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    have = path.stat().st_size if path.exists() else 0
    if have != SIZE:
        req = urllib.request.Request(URL, headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(req, timeout=60) as resp:
            # Append only if the server really resumed (206); otherwise it sent the whole file, so start over
            with open(path, "ab" if have and resp.status == 206 else "wb") as f:
                while chunk := resp.read(1 << 22):
                    f.write(chunk)
    with open(path, "rb") as f:
        head = f.read(4)
        f.seek(-4, 2)
        tail = f.read(4)
    if path.stat().st_size != SIZE or head != b"PAR1" or tail != b"PAR1":
        raise SystemExit(f"{path} is incomplete or damaged: delete it and run again")
    return path


def cycle_bounds(ids):
    """Start index and length of each cycle; rows of one cycle must be contiguous."""
    starts = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]])
    if len(starts) != len(np.unique(ids)):
        raise ValueError("cycle rows are not contiguous")
    return starts, np.diff(np.r_[starts, len(ids)])


def cycle_mean(x, starts, counts, mask=None):
    if mask is None:
        return np.add.reduceat(x, starts) / counts
    total = np.add.reduceat(np.where(mask, x, 0.0), starts)
    return total / np.maximum(np.add.reduceat(mask.astype(float), starts), 1)


def cycle_std(x, starts, counts):
    m = np.add.reduceat(x, starts) / counts
    return np.sqrt(np.maximum(np.add.reduceat(x * x, starts) / counts - m * m, 0))


def joint_summaries(a, starts, counts):
    """Per-cycle summaries for one joint; `a` maps JOINT_SIGNALS names to 1-D arrays."""
    v = a["joint_velocity"]
    resid = a["torque_sensor_a"] - a["computed_torque"]
    out = {
        # how hard the motor works
        "effort": cycle_mean(np.abs(a["motor_torque"]), starts, counts),
        # joint torque the dynamics model doesn't explain: outside forces such as collisions or extra mass
        "unexplained": cycle_mean(np.abs(resid), starts, counts),
        # motor torque minus delivered joint torque, signed with the motion: friction-like losses in the drive
        "drive_friction": cycle_mean((a["motor_torque"] - a["torque_sensor_a"]) * np.sign(v), starts, counts,
                                     np.abs(v) > MOVING),
        # electrical power turned into heat instead of motion
        "elec_loss": cycle_mean(a["power_motor_el"] - a["power_motor_mech"], starts, counts),
        # field-axis current, ideally near zero; commutation errors raise it
        "id_current": cycle_mean(np.abs(a["motor_id"]), starts, counts),
        # fast fluctuation of joint torque
        "vibration": cycle_std(np.r_[0.0, np.diff(a["torque_sensor_a"])], starts, counts),
        # how far the joint lags its commanded position
        "tracking_err": cycle_mean(np.abs(a["target_position"] - a["joint_position"]), starts, counts),
        # Added after a first look at the results, to catch brief events; reported only as a robustness check
        "unexplained_signed": cycle_mean(resid, starts, counts),
        "impact": np.maximum.reduceat(np.abs(np.r_[0.0, np.diff(a["torque_sensor_a"])]), starts),
        "tracking_peak": np.maximum.reduceat(np.abs(a["target_position"] - a["joint_position"]), starts),
    }
    med = np.repeat([np.median(resid[s:s + n]) for s, n in zip(starts, counts)], counts)
    out["unexplained_peak"] = np.maximum.reduceat(np.abs(resid - med), starts)
    return out


def summarise(path):
    import pyarrow.parquet as pq

    read = lambda cols: pq.read_table(path, columns=cols).to_pandas()
    meta = read(["sample", "anomaly", "category", "setting", "io_current", "robot_current", "robot_voltage"])
    starts, counts = cycle_bounds(meta["sample"].to_numpy())
    c = pd.DataFrame({"sample": meta["sample"].to_numpy()[starts],
                      "anomaly": meta["anomaly"].to_numpy()[starts].astype(bool),
                      "category": meta["category"].to_numpy()[starts].astype(int),
                      "variant": meta["setting"].to_numpy()[starts].astype(int),
                      "duration_s": counts * 0.01})
    c["io_current"] = cycle_mean(meta["io_current"].to_numpy(float), starts, counts)
    c["robot_power_w"] = cycle_mean((meta["robot_current"] * meta["robot_voltage"]).to_numpy(float), starts, counts)
    del meta
    # One joint at a time, each column read straight into NumPy: peak memory stays a few hundred MB.
    column = lambda name: pq.read_table(path, columns=[name]).column(0).to_numpy().astype(float)
    for j in range(1, 7):
        for name, values in joint_summaries({s: column(f"{s}_{j}") for s in JOINT_SIGNALS}, starts, counts).items():
            c[f"{name}_{j}"] = values
    return c


def split(c):
    """Training set, recheck set and evaluation set (later normal sessions split in recording order)."""
    train = c[c.variant == TRAIN_VARIANT]
    later = c[(c.category == NORMAL) & (c.variant != TRAIN_VARIANT)]
    rank = later.groupby("variant")["sample"].rank(method="first")
    early = rank <= later.groupby("variant")["sample"].transform("size") / 2
    return train, later[early], pd.concat([later[~early], c[c.anomaly]])


def scaler(ref, cols):
    med = ref[cols].median()
    spread = 1.4826 * (ref[cols] - med).abs().median() + 1e-9
    return lambda d: ((d[cols] - med) / spread).to_numpy()


def mahalanobis(fit, score):
    from sklearn.covariance import LedoitWolf   # imported here: scoring a single cycle needs only NumPy

    lw = LedoitWolf().fit(fit)
    d = score - lw.location_
    return np.einsum("ij,jk,ik->i", d, lw.precision_, d)


def fit_and_score(base, evaluation, cols, scorer):
    from sklearn.model_selection import KFold

    z = scaler(base, cols)
    xb, xe = z(base), z(evaluation)
    oof = np.zeros(len(xb))
    for fit_i, hold_i in KFold(5, shuffle=True, random_state=0).split(xb):
        oof[hold_i] = scorer(xb[fit_i], xb[hold_i])
    return scorer(xb, xe), float(np.quantile(oof, 0.99))


def upfront_columns(c):
    """The 45 summaries chosen before looking at any results (the later additions are excluded)."""
    return [x for x in c.columns if x not in ("sample", "anomaly", "category", "variant")
            and not x.startswith(ADDED_LATER)]


# Readable names for the summaries, for showing which one deviated most in a cycle.
SUMMARY_NAMES = {"effort": "motor effort", "unexplained": "unexplained torque", "drive_friction": "drive friction",
                 "elec_loss": "electrical loss", "id_current": "field current", "vibration": "torque vibration",
                 "tracking_err": "tracking error"}
CELL_NAMES = {"duration_s": "cycle time", "io_current": "tool I/O current", "robot_power_w": "robot power"}


def summary_label(column):
    """'drive_friction_3' -> 'J3 drive friction'."""
    if column in CELL_NAMES:
        return CELL_NAMES[column]
    name, joint = column.rsplit("_", 1)
    return f"J{joint} {SUMMARY_NAMES.get(name, name)}"


def fit_detector(c):
    """The study's main setting: re-baselined normal model, the 45 upfront summaries, Mahalanobis distance.

    Fitted on the training session plus the recheck half of the later normal sessions; the alarm threshold is the
    99th percentile of out-of-fold scores on those same cycles. Returns plain arrays (saved with save_detector)
    and the held-out evaluation cycles, the only ones the live replay may show.
    """
    from sklearn.covariance import LedoitWolf
    from sklearn.model_selection import KFold

    train, recheck, evaluation = split(c)
    base, cols = pd.concat([train, recheck]), upfront_columns(c)
    med = base[cols].median()
    spread = 1.4826 * (base[cols] - med).abs().median() + 1e-9
    xb = ((base[cols] - med) / spread).to_numpy()
    oof = np.zeros(len(xb))
    for fit_i, hold_i in KFold(5, shuffle=True, random_state=0).split(xb):
        oof[hold_i] = mahalanobis(xb[fit_i], xb[hold_i])
    lw = LedoitWolf().fit(xb)
    detector = {"columns": np.array(cols), "median": med.to_numpy(), "spread": spread.to_numpy(),
                "location": lw.location_, "precision": lw.precision_,
                "threshold": np.array(float(np.quantile(oof, 0.99)))}
    return detector, evaluation


def score_cycle(detector, summaries):
    """Mahalanobis score of one cycle, and the summary that deviates most (name, deviation in typical spreads)."""
    x = np.array([summaries[c] for c in detector["columns"]], dtype=float)
    z = (x - detector["median"]) / detector["spread"]
    d = z - detector["location"]
    worst = int(np.argmax(np.abs(z)))
    return float(d @ detector["precision"] @ d), str(detector["columns"][worst]), float(z[worst])


def save_detector(detector, path):
    np.savez(path, **detector)


def load_detector(path):
    with np.load(path, allow_pickle=False) as f:
        d = {k: f[k] for k in f.files}
    d["threshold"] = float(d["threshold"])
    return d
