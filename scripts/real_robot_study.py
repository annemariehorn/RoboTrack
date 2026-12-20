"""Offline study: RoboTrack's detection approach on real robot data (voraus-AD).

voraus-AD (Brockmann et al., IEEE Transactions on Robotics, 2024) records a real collaborative robot arm doing an
industrial pick-and-place task: 2,122 cycles of about 11 s at 100 Hz, 1,367 normal and 755 with one of 12
deliberately caused faults. The dataset is licensed CC BY-NC-SA 4.0, so it is never stored in this repository;
this script downloads the authors' file into ~/.cache/robotrack/voraus/, outside the
repository, and verifies it before use.

Protocol (no fault labels are used for training, feature choice or alarm thresholds):
1. Summarise each cycle per joint with physical quantities: motor effort, joint torque the robot's own dynamics
   model can't explain, drive friction, electrical losses, field-axis current, vibration, position tracking.
2. Train on the official training set only: 948 normal cycles from the first recording session.
3. Score held-out cycles with a Mahalanobis distance (plus two simpler scorers for comparison) and raise an
   alarm above the 99th percentile of out-of-fold training scores.
4. Normal behaviour shifts between later recording sessions, so three settings are compared:
     first session only   the official setup
     drift-stable only    summaries whose median stays put across normal sessions (judged on the recheck half)
     re-baselined         the normal model is refitted with confirmed-normal cycles from later sessions
   Later normal sessions are split in recording order: the earlier half is the "recheck" set used for
   re-baselining and stability checks, the later half is held out with all faulty cycles for evaluation.
5. The official split (train on the first session, test on all 1,174 test cycles) is also scored as in the
   paper, for comparison with its published results.

Usage:  pip install -r requirements-dev.txt   (adds pyarrow; the services don't need it)
        python -m scripts.real_robot_study
Writes docs/real-robot-results.json.
"""
import argparse
import json
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf
from sklearn.ensemble import IsolationForest
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import KFold

URL = "https://media.vorausrobotik.com/voraus-ad-dataset-100hz.parquet"
SIZE = 1_115_942_833                      # bytes, as served on 2026-12-20
# Kept outside the repository, so it can never be committed or copied into a Docker image
DATA = Path.home() / ".cache" / "robotrack" / "voraus" / "voraus-ad-dataset-100hz.parquet"
OUT = Path("docs/real-robot-results.json")

TRAIN_VARIANT = 72                        # PRE_A: normal cycles recorded before any faults (official training set)
SESSIONS = {73: "PRE_B", 74: "BETWEEN_A", 75: "BETWEEN_B", 76: "BETWEEN_C"}  # later normal sessions
FAULTS = {0: "Axis friction", 1: "Extra axis weight", 2: "Collision: foam", 3: "Collision: cable",
          4: "Collision: carton", 5: "Misgrip (gripper off)", 6: "Losing the can", 7: "Can weight varies",
          8: "Cable tied to arm", 9: "Invalid grip position", 10: "Motor miscommutation", 11: "Unstable platform"}
NORMAL = 12
# Joint that each variant affects, from the variant names in the authors' code (A1_A ... A6_MEDIUM)
FAULT_JOINT = {0: dict(zip(range(14), [1, 1, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 6, 6])),
               10: {62: 1, 63: 1, 64: 2, 65: 3, 66: 4, 67: 5, 68: 6}}
MOVING = 0.05                             # rad/s: a joint counts as moving above this speed
STABLE_LIMIT = 1.5                        # max median shift (in typical spreads) for a drift-stable summary
JOINT_SIGNALS = ["motor_torque", "torque_sensor_a", "computed_torque", "joint_velocity", "power_motor_el",
                 "power_motor_mech", "motor_id", "target_position", "joint_position"]
UPFRONT = ("effort", "unexplained", "drive_friction", "elec_loss", "id_current", "vibration", "tracking_err")
ADDED_LATER = ("unexplained_signed", "unexplained_peak", "impact", "tracking_peak")


def download(path=DATA):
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
    for j in range(1, 7):  # one joint at a time keeps memory near 200 MB
        d = read([f"{s}_{j}" for s in JOINT_SIGNALS])
        for name, values in joint_summaries({s: d[f"{s}_{j}"].to_numpy(float) for s in JOINT_SIGNALS},
                                            starts, counts).items():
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
    lw = LedoitWolf().fit(fit)
    d = score - lw.location_
    return np.einsum("ij,jk,ik->i", d, lw.precision_, d)


def isolation_forest(fit, score):
    return -IsolationForest(n_estimators=400, random_state=0).fit(fit).score_samples(score)


def worst_z(fit, score):
    return np.abs(score).max(axis=1)


SCORERS = {"Mahalanobis": mahalanobis, "Isolation Forest": isolation_forest, "Worst z-score": worst_z}


def fit_and_score(base, evaluation, cols, scorer):
    z = scaler(base, cols)
    xb, xe = z(base), z(evaluation)
    oof = np.zeros(len(xb))
    for fit_i, hold_i in KFold(5, shuffle=True, random_state=0).split(xb):
        oof[hold_i] = scorer(xb[fit_i], xb[hold_i])
    return scorer(xb, xe), float(np.quantile(oof, 0.99))


def auroc(normal_scores, fault_scores):
    return float(roc_auc_score(np.r_[np.zeros(len(normal_scores)), np.ones(len(fault_scores))],
                               np.r_[normal_scores, fault_scores]))


def report(evaluation, scores, threshold):
    y = evaluation.anomaly.to_numpy()
    alarm = scores > threshold
    out = {"auroc": round(auroc(scores[~y], scores[y]), 3), "faults_caught": round(float(alarm[y].mean()), 3),
           "false_alarms": round(float(alarm[~y].mean()), 3), "per_fault": {}, "false_alarms_by_session": {}}
    for k, name in FAULTS.items():
        m = (evaluation.category == k).to_numpy()
        out["per_fault"][name] = {"n": int(m.sum()), "auroc": round(auroc(scores[~y], scores[m]), 3),
                                  "caught": round(float(alarm[m].mean()), 3)}
    for v, name in SESSIONS.items():
        m = ((evaluation.variant == v) & ~evaluation.anomaly).to_numpy()
        out["false_alarms_by_session"][name] = {"n": int(m.sum()), "false_alarms": int(alarm[m].sum())}
    return out


def bootstrap(evaluation, scores, threshold, rounds=2000):
    """95% intervals: resample normal cycles and each fault group with replacement."""
    rng = np.random.default_rng(0)
    y = evaluation.anomaly.to_numpy()
    normal = np.flatnonzero(~y)
    groups = {name: np.flatnonzero((evaluation.category == k).to_numpy()) for k, name in FAULTS.items()}
    draws = {"auroc": [], "faults_caught": [], "false_alarms": [], **{n: [] for n in groups}}
    for _ in range(rounds):
        bn = rng.choice(normal, len(normal))
        picks = {n: rng.choice(g, len(g)) for n, g in groups.items()}
        bf = np.concatenate(list(picks.values()))
        draws["auroc"].append(auroc(scores[bn], scores[bf]))
        draws["faults_caught"].append(np.mean(scores[bf] > threshold))
        draws["false_alarms"].append(np.mean(scores[bn] > threshold))
        for n, g in picks.items():
            draws[n].append(auroc(scores[bn], scores[g]))
    return {k: [round(float(np.quantile(v, 0.025)), 3), round(float(np.quantile(v, 0.975)), 3)]
            for k, v in draws.items()}


def localise(c, base, cols):
    """Which joint is at fault, for the two fault types whose affected joint is recorded."""
    z = pd.DataFrame(scaler(base, cols)(c), columns=cols, index=c.index)
    out = {}
    for cat, joints in FAULT_JOINT.items():
        sub = c[c.category == cat]
        true = sub.variant.map(joints).to_numpy()
        for clue, pick in (("motor effort only", lambda j: [f"effort_{j}"]),
                           ("all of the joint's summaries", lambda j: [f for f in cols if f.endswith(f"_{j}")])):
            guess = np.column_stack([z.loc[sub.index, pick(j)].abs().max(axis=1) for j in range(1, 7)]).argmax(1) + 1
            hits = pd.Series(guess == true).groupby(true).mean()
            out[f"{FAULTS[cat]} / {clue}"] = {"right_joint": round(float(np.mean(guess == true)), 3),
                                               "by_joint": {f"J{k}": round(float(v), 2) for k, v in hits.items()}}
    return out


def official_split(c, cols):
    train, test = c[c.variant == TRAIN_VARIANT], c[c.variant != TRAIN_VARIANT]
    z = scaler(train, cols)
    s = mahalanobis(z(train), z(test))
    normal = s[(test.category == NORMAL).to_numpy()]
    per = {name: round(100 * auroc(normal, s[(test.category == k).to_numpy()]), 1) for k, name in FAULTS.items()}
    return {"mean_auroc_pct": round(float(np.mean(list(per.values()))), 1), "per_fault_auroc_pct": per}


def session_shift(c, train):
    normal = c[c.category == NORMAL]
    names = {TRAIN_VARIANT: "PRE_A (training)", **SESSIONS}
    return {f: {names[v]: round(float(normal[normal.variant == v][f].median()), 5) for v in names}
            for f in ("id_current_6", "io_current")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA)
    args = parser.parse_args()
    c = summarise(download(args.data))
    feats = [x for x in c.columns if x not in ("sample", "anomaly", "category", "variant")]
    upfront = [f for f in feats if not f.startswith(ADDED_LATER)]
    train, recheck, evaluation = split(c)
    z_recheck = pd.DataFrame(scaler(train, upfront)(recheck), columns=upfront)
    drift = z_recheck.groupby(recheck.variant.to_numpy()).median().abs().max()
    stable = [f for f in upfront if drift[f] < STABLE_LIMIT]
    rebased = pd.concat([train, recheck])

    results = {
        "dataset": {"name": "voraus-AD (100 Hz)", "source": URL, "license": "CC BY-NC-SA 4.0",
                    "citation": "J. T. Brockmann, M. Rudolph, B. Rosenhahn, B. Wandt, The voraus-AD Dataset for "
                                "Anomaly Detection in Robot Applications, IEEE Transactions on Robotics, 2024",
                    "cycles": len(c), "normal": int((~c.anomaly).sum()), "faulty": int(c.anomaly.sum())},
        "split": {"train_normal": len(train), "recheck_normal": len(recheck),
                  "eval_normal": int((~evaluation.anomaly).sum()), "eval_faulty": int(evaluation.anomaly.sum())},
        "summaries": {"upfront": len(upfront), "drift_stable": len(stable), "with_later_additions": len(feats)},
        "session_shift_medians": session_shift(c, train),
        "settings": {},
    }
    for setting, base, cols in (("first session only", train, upfront), ("drift-stable only", train, stable),
                                ("re-baselined", rebased, upfront)):
        for name, scorer in SCORERS.items():
            s, thr = fit_and_score(base, evaluation, cols, scorer)
            results["settings"][f"{setting} / {name}"] = report(evaluation, s, thr)
    s, thr = fit_and_score(rebased, evaluation, upfront, mahalanobis)
    results["re_baselined_intervals_95"] = bootstrap(evaluation, s, thr)
    s2, thr2 = fit_and_score(rebased, evaluation, feats, mahalanobis)
    r2 = report(evaluation, s2, thr2)
    results["robustness_with_later_additions"] = {k: r2[k] for k in ("auroc", "faults_caught", "false_alarms")}
    results["official_split"] = {"upfront": official_split(c, upfront), "with_later_additions": official_split(c, feats),
                                 "paper_mvt_flow_mean_pct": 93.6, "paper_best_baseline_mean_pct": 87.4}
    results["joint_localisation"] = localise(c, rebased, upfront)

    OUT.write_text(json.dumps(results, indent=2) + "\n")
    main_row = results["settings"]["re-baselined / Mahalanobis"]
    print(f"re-baselined: AUROC {main_row['auroc']} | caught {main_row['faults_caught']:.0%} | "
          f"false alarms {main_row['false_alarms']:.0%} -> {OUT}")


if __name__ == "__main__":
    main()
