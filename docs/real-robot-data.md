# Real robot data: voraus-AD

Every other result in this repository comes from RoboTrack's own simulator, where the faults were designed to be told apart. This offline study tests the same approach on a real robot arm: summarise each work cycle with physical quantities, learn what normal looks like, and flag what doesn't fit. The study itself runs offline. Its main detector also scores a live replay of the held-out cycles on the dashboard's Real robot panel ([README](../README.md#real-robot-data)).

Every number below comes from [real-robot-results.json](real-robot-results.json), produced by `python -m scripts.real_robot_study`.

## The data

[voraus-AD](https://github.com/vorausrobotik/voraus-ad-dataset) was published by Brockmann, Rudolph, Rosenhahn and Wandt (IEEE Transactions on Robotics, 2024). A six-axis collaborative robot with a vacuum gripper picks up a can that a conveyor presents at a randomly varying position, and places it at a fixed target. Each sample is one pick-and-place cycle of about 11 seconds. The controller data was recorded at 500 Hz; this study uses the authors' 100 Hz version, which contains commanded and measured position, velocity and torque for every joint, two joint torque sensors, motor currents, voltages and power.

There are 2,122 cycles: 1,367 normal and 755 with one of 12 deliberately caused faults:

| Kind | Faults |
|---|---|
| Axis wear | Extra friction at a joint (foam strapped around it with a tension belt); motor miscommutation (motor commutation deliberately miscalibrated) |
| Gripping | Misgrip (gripper switched off); losing the can (gripper opens mid-move); gripping at an invalid position |
| Process | Extra weight on an axis; collisions with foam, a hanging cable or a carton; varying can weight; a cable tied to the arm; an unstable platform |

The data is licensed [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/), so it is not stored in this repository. The script downloads the authors' file into `~/.cache/robotrack/voraus/`, outside the repository, and checks its size and format before use.

## Approach

Each cycle is reduced to 45 numbers: 7 per joint plus cycle length, gripper circuit current and total robot power. These were chosen before looking at any results:

| Summary | What it measures | Faults it should reveal |
|---|---|---|
| Motor effort | Average motor torque | Anything that makes the motor work harder |
| Unexplained torque | Joint torque the robot's own dynamics model doesn't predict | Outside forces: collisions, extra mass |
| Drive friction | Motor torque minus delivered joint torque, signed with the motion | Friction in the drive |
| Electrical loss | Electrical power that isn't turned into motion | Inefficient motors |
| Field-axis current | Motor current that produces no torque; ideally near zero | Commutation errors |
| Vibration | Fast fluctuation of joint torque | Loose or unstable mounting |
| Tracking error | How far the joint lags its commanded position | Obstruction, overload |

The protocol uses no fault labels for training, for choosing features or for setting the alarm threshold:

- **Training:** the official training set only, 948 normal cycles from the first recording session.
- **Scoring:** each cycle gets a Mahalanobis distance from normal, a standard way to measure how unusual a combination of values is.
- **Alarm threshold:** the 99th percentile of training scores, each computed by a model that hadn't seen that cycle (5-fold). The target is 1% false alarms.
- **Evaluation:** cycle numbers follow recording order within a session. The later normal sessions are therefore split in time: the earlier half (208 cycles) may be used to recheck or update the model, and the later half (211 cycles) is held out with all 755 faulty cycles.

## Finding 1: what counts as normal moves between sessions

Normal cycles from different recording sessions don't look the same. Two examples (median per session):

| Session | Joint 6 field-axis current | Gripper circuit current |
|---|---:|---:|
| PRE_A (training) | 0.00812 | 0.08973 |
| PRE_B | 0.00801 | 0.08995 |
| BETWEEN_A | 0.00801 | 0.08934 |
| BETWEEN_B | 0.01066 | 0.08907 |
| BETWEEN_C | 0.01052 | 0.08855 |

The joint 6 field-axis current sits about 30% higher in two of the later normal sessions. Something about the robot changed between sessions, and the dataset doesn't record what. It doesn't record the order of the sessions either.

A detector that knows only the first session treats this as a fault. It still scores an AUROC of 0.90, but at its alarm threshold it flags 60% of the held-out normal cycles, including every one from the BETWEEN_B and BETWEEN_C sessions. AUROC never sets a threshold, so it hides this. A plant running that detector would be flooded with alarms.

## Finding 2: re-baselining fixes most of it

| Setting (Mahalanobis) | AUROC | Faults caught | False alarms |
|---|---:|---:|---:|
| First session only | 0.898 | 98% | 60% |
| Only the 30 summaries that stay stable across normal sessions | 0.765 | 44% | 1.9% |
| **Re-baselined** with the earlier half of the later normal sessions | **0.957** | **69%** | **2.4%** |

Re-baselining is what a plant would do after confirming that a period of operation was normal. Its 95% intervals (bootstrap, 2,000 resamples) are 0.943–0.968 for AUROC, 66–72% for faults caught and 0.5–4.7% for false alarms. The 5 false alarms out of 211 held-out normal cycles come from the two sessions that moved (2 of 22 and 3 of 10), because the recheck half held few of their cycles.

Two simpler scorers did worse in every setting. Re-baselined, Isolation Forest reached an AUROC of 0.780 and the worst single z-score reached 0.857 (all settings are in the results file).

Re-baselined results per fault:

| Fault | Cycles | AUROC (95% interval) | Caught |
|---|---:|---|---:|
| Motor miscommutation | 89 | 0.999 (0.997–1.000) | 99% |
| Misgrip (gripper off) | 11 | 1.000 (1.000–1.000) | 100% |
| Cable tied to arm | 10 | 1.000 (1.000–1.000) | 100% |
| Invalid grip position | 12 | 0.982 (0.953–0.999) | 92% |
| Axis friction | 144 | 0.979 (0.966–0.988) | 83% |
| Extra axis weight | 156 | 0.959 (0.940–0.974) | 75% |
| Collision: cable | 48 | 0.970 (0.948–0.987) | 65% |
| Losing the can | 74 | 0.959 (0.935–0.978) | 65% |
| Unstable platform | 37 | 0.955 (0.923–0.980) | 57% |
| Collision: carton | 22 | 0.879 (0.808–0.936) | 45% |
| Collision: foam | 72 | 0.921 (0.886–0.950) | 39% |
| Can weight varies | 80 | 0.899 (0.860–0.935) | 38% |

Faults that change how hard the drives work for the whole cycle are caught almost every time. Brief collisions and small changes in can weight are the hardest, because a cycle-long summary dilutes a short event.

## Finding 3: the physics checks

The engineering notes argue that a worn drive shows up as more motor effort for the same motion. For two fault types the dataset records which joint was affected, so the idea can be tested on real hardware. For each faulty cycle, the guess is the joint whose summaries stray furthest from normal:

| Fault | Clue | Right joint | By joint (J1–J6) |
|---|---|---:|---|
| Motor miscommutation | Motor effort only | 96% | 100%, 100%, 100%, 100%, 100%, 71% |
| Motor miscommutation | All of the joint's summaries | 63% | 100%, 27%, 92%, 54%, 5%, 100% |
| Axis friction | Motor effort only | 26% | 80%, 10%, 0%, 73%, 6%, 0% |
| Axis friction | All of the joint's summaries | 66% | 100%, 81%, 0%, 80%, 55%, 100% |

- **Miscommutation confirms the idea.** A miscalibrated motor needs more current for the same torque, so motor effort alone points to the right joint 96% of the time.
- **Friction shows up differently.** Foam strapped around a joint shows in the joint's other summaries more than in motor effort, so all of them together do better (66%). Joint 3 is never identified.
- **One rule doesn't fit both.** A diagnostic system would first classify the likely cause, as RoboTrack's work orders do, and then use the clue that suits it.

## Comparison with the paper

Under the paper's own protocol (train on the first session, test on all 1,174 test cycles, average the per-fault AUROC), these summaries with a Mahalanobis distance score 91.4%. The paper reports 93.6% for its deep model, MVT-Flow, and 87.4% for its best other method.

The simple approach does better on cable and carton collisions (89.7% vs 84.7%, 90.3% vs 88.3%) but worse on foam collisions (85.1% vs 87.5%). It does worse on losing the can (84.4% vs 96.2%) and varying can weight (73.6% vs 85.1%), the faults that show up in short moments of the cycle. Like every AUROC comparison, this ignores the alarm threshold, and with it the session problem in Finding 1.

## What this means for RoboTrack

- **"Normal" needs reconfirming.** Both here and in the simulator ([engineering notes](engineering-notes.md#a-lesson-adaptive-baselines-can-learn-a-slow-fault-as-normal)), a fixed or blindly adapting idea of normal fails. The fix is to re-baseline deliberately, with operation someone has confirmed was healthy.
- **Physics-based summaries carry real signal.** A small set of interpretable numbers gets within a few points of a deep model on real data, and each alarm can be explained in engineering terms.
- **Short events need short windows.** Collisions would be better served by scoring each phase of the cycle, or every second, rather than whole cycles.
- **Diagnose, then locate.** Different faults reveal their joint through different signals.

## Limits

- **Small held-out set:** only 211 held-out normal cycles, so the false-alarm rate is uncertain (0.5–4.7%).
- **Few examples of some faults:** three fault types have 10–12 cycles each.
- **Unknown recording session:** the session each faulty cycle was recorded in isn't known, so part of a fault's score could come from the session rather than the fault.
- **Per-cycle detection:** each decision waits for the end of a cycle, up to about 11 seconds.
- **Lab faults:** the faults were caused deliberately in a lab, often more abruptly than real wear.
- **Later additions:** four extra summary types were added after a first look at the results (signed and peak unexplained torque, impact, peak tracking error). They're excluded from every number above. With them included, the re-baselined detector scores an AUROC of 0.955, catches 73% and gives 4.3% false alarms, about the same.
- **Joint labels:** which joint each variant affects comes from the variant names in the authors' code.

## Reproduce

```bash
pip install -r requirements-dev.txt
python -m scripts.real_robot_study        # downloads about 1.1 GB on first run, then about a minute
```

Dataset: J. T. Brockmann, M. Rudolph, B. Rosenhahn and B. Wandt, "The voraus-AD Dataset for Anomaly Detection in Robot Applications," *IEEE Transactions on Robotics*, 2024. Licensed CC BY-NC-SA 4.0.
