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
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import roc_auc_score

from robotrack.voraus import (FAULTS, NORMAL, SESSIONS, TRAIN_VARIANT, URL, download, fit_and_score, mahalanobis,
                              scaler, split, summarise, upfront_columns)

# Kept outside the repository, so it can never be committed or copied into a Docker image
DATA = Path.home() / ".cache" / "robotrack" / "voraus" / "voraus-ad-dataset-100hz.parquet"
OUT = Path("docs/real-robot-results.json")

# Joint that each variant affects, from the variant names in the authors' code (A1_A ... A6_MEDIUM)
FAULT_JOINT = {0: dict(zip(range(14), [1, 1, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 6, 6])),
               10: {62: 1, 63: 1, 64: 2, 65: 3, 66: 4, 67: 5, 68: 6}}
STABLE_LIMIT = 1.5                        # max median shift (in typical spreads) for a drift-stable summary


def isolation_forest(fit, score):
    return -IsolationForest(n_estimators=400, random_state=0).fit(fit).score_samples(score)


def worst_z(fit, score):
    return np.abs(score).max(axis=1)


SCORERS = {"Mahalanobis": mahalanobis, "Isolation Forest": isolation_forest, "Worst z-score": worst_z}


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
    upfront = upfront_columns(c)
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
