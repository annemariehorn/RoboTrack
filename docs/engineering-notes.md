# Engineering notes: fault physics

Why each simulated fault looks the way it does, what that does to the measurements, and what the classifier learned to use. The measured numbers below come from [fault-signatures.json](fault-signatures.json), produced by `python -m scripts.fault_signatures`. That script replays 6 simulated hours (seeds 911–913, which were never used for training) through the live analytics code.

## A healthy joint

Each joint follows a periodic motion. The simulator derives the other readings from that motion:

- **Torque** follows the task's load and the motion phase, scaled to the joint: the base, shoulder and elbow carry the most, the wrist axes the least.
- **Power** is an 8 W idle draw plus mechanical power (torque × angular speed) divided by a nominal efficiency of 0.86.
- **Motor temperature** moves toward a load-dependent steady state with a first-order lag. Its time constant is 50 s, much shorter than a real motor's (minutes to hours), so that changes show up within a demo.
- **Vibration** rises with speed and torque, plus noise that is correlated from one reading to the next, as real sensor noise usually is.

Because "normal" vibration depends on how fast and how hard the joint is working, a fixed threshold would either miss early faults or alarm constantly. The vibration model therefore predicts each reading from the current load and alarms on the accumulated excess (CUSUM), not on the raw value.

## The four faults

| Fault | What is physically happening | What it does to the measurements | How the simulator models it |
|---|---|---|---|
| **Bearing wear** | Pitting and spalling on the rolling surfaces. Each rolling element strikes the damage as it passes. | Vibration climbs steadily as the damage spreads; a little friction heat. | Vibration rises with the fault's progress; slight extra heat. |
| **Lubrication loss** | The grease film thins, so surfaces rub instead of rolling on oil. | Friction makes the motor work harder and run hot. Vibration barely changes until the surfaces are damaged, which is late. | Torque creeps up (up to about 14% at typical severity) and heat rises strongly; almost no vibration. |
| **Gear backlash** | Worn teeth leave a gap. When the load reverses direction, the teeth separate and strike each other. | Vibration impacts each time the joint changes direction, while motion at speed stays fairly smooth; lost motion in position. | Impact vibration whenever speed falls below 30% of its peak (at a reversal); small torque ripple. |
| **Overload** | A payload that is too heavy, or a jam or collision. | Torque and motor current jump at once. Copper losses grow with the square of current, so heat follows quickly. | Torque up 50% (scaled by severity), power with it, heat ramping up over the first third of the fault. |

## What the data shows

Median values of the classifier's features during each fault, on held-out data:

| Feature | Normal | Bearing wear | Lubrication loss | Gear backlash | Overload |
|---|---:|---:|---:|---:|---:|
| Vibration above the model's prediction (mm/s) | 0.00 | **0.43** | 0.02 | 0.27 | 0.34 |
| Extra vibration at direction reversals (mm/s) | −0.02 | −0.02 | −0.02 | **0.98** | −0.03 |
| Torque vs. the joint's learned normal | 0% | 0% | +6% | 0% | **+33%** |
| Temperature above learned normal (°C) | 0.0 | 1.0 | **5.1** | 1.4 | **4.3** |
| Heating rate (°C per minute) | 0.0 | 0.9 | **3.7** | 0.7 | **6.4** |
| Vibration model's CUSUM score (alarm at 8) | 0 | 15 | **0** | 14.4 | 15 |

Each fault has its own column pattern, which is why they can be told apart:

- **Bearing wear:** high vibration, little heat.
- **Lubrication loss:** heat with no vibration. Its CUSUM score stays at 0, which is why the vibration model alone missed all 27 lubrication faults in the evaluation, while the classifier caught every one.
- **Gear backlash:** vibration concentrated at reversals.
- **Overload:** a torque jump with fast heating.

## What the classifier relies on

Permutation importance on the same data measures how much the classifier's macro F1 drops when one feature's values are shuffled:

| Feature | F1 drop |
|---|---:|
| CUSUM score | 0.30 |
| Extra vibration at reversals | 0.22 |
| Torque vs. learned normal | 0.22 |
| Heating rate | 0.21 |
| Vibration above prediction | 0.11 |
| Joint number | 0.04 |
| Vibration variability | 0.03 |
| Temperature above learned normal | 0.03 |
| Recent vibration above prediction | 0.01 |
| Vibration trend | 0.00 |

The top four line up with the physics, one feature for each fault: CUSUM for bearing wear, torque for overload, reversal impacts for backlash, and heating rate for lubrication loss. Features that carry the same information as another share credit, so a low score doesn't mean a feature is useless. For example, "temperature above normal" scores low because heating rate already says most of the same thing.

## A lesson: adaptive baselines can learn a slow fault as normal

The torque and temperature baselines keep adapting so that each joint gets its own "normal". At first they froze only when the vibration model became suspicious. That works for faults that change vibration, but lubrication loss never trips the vibration model, so its baselines kept learning. The torque baseline adapts with a time constant of about a minute, while lubrication torque creeps up over two to four minutes. The baseline followed the creep, so the measured torque excess was only +2% even though the real increase reaches about 14%.

The fix: the baselines also stop learning while the motor heats up faster than a healthy joint does. The threshold is 0.02 °C per reading, about 0.6 °C per minute; a warm, healthy joint stays below 0.006. Lubrication loss and overload both heat the motor, and a heating rate needs no baseline of its own, so it can't be absorbed. The rule starts after a motor's first three minutes, so warming up from a start is still learned. Freezing whenever the classifier is suspicious would seem the obvious choice, but the classifier is trained on replays that run without a classifier, so its features would then differ between training and live use. The heating rate comes from the readings themselves, so they stay identical.

On held-out seeds 911–913, the median torque excess during lubrication loss rose from +2% to +6% (90th percentile: +4% to +12%). Healthy readings and the other faults are unchanged. I then retrained the classifier on the corrected features, so training and live use see the same values. It catches lubrication loss no sooner (still a median of about 25 seconds): the alert opens in the fault's first seconds, before a creeping baseline has had time to drift. The fix matters for the rest of the fault, while the work order is open. On the held-out tests the retrained model opens the same work orders with one fewer false alarm.

On real equipment I would also compare against a fixed reference recorded at commissioning, so that slow degradation over weeks can't be absorbed into "normal".

## A lesson: a 2-hour test missed a slow build-up

The live site's nightly report showed 92–97% of work orders naming the right cause, with a median of 18–20 seconds to open one. The offline test showed 100% and 8 seconds. The difference was a bug that only builds up over hours, and the test runs were too short to show it.

The vibration model only updated a joint's learned vibration level from readings within 0.25 mm/s of its forecast, so that a fault's extra vibration would not become the new normal. That rule also blocked readings far *below* the forecast. After a fault ended, the learned level could stay above the joint's real vibration and never come back down. On a simulated day (seed 911), 1 of 24 joints was stuck after 2 hours, 6 after 8 hours and 13 after 23 hours. A stuck joint has to climb further before it looks abnormal, so its faults were caught later. Its classifier inputs were also off, which is how overloads came to be diagnosed as lubrication loss.

Faults only add vibration, so the fix is to refuse only readings above the forecast. With it, no joint got stuck over 24 hours. For faults after the first 2 hours of three long runs (seeds 911 and 912 for 24 hours, the live seed 706 for 48 hours), the right cause rose from 92–98% to 99–100% and the median time to a work order fell from 14–20 seconds to 8–16 seconds. False work orders were about the same: 6 before and 7 after, in 96 hours. The standard 2-hour test opened the same work orders as before, with the same causes and timing.

The evaluation now also runs a held-out seed for 24 hours and reports faults after the first 2 hours separately. The live nightly report is what caught this, which is the reason for having one. The first full day live with the fix (December 21) matched the 24-hour test: 270 of 272 faults caught, all 270 with the right cause, and a median of 12 seconds to a work order.

## From diagnosis to action

Severity comes from the worst point of the alert:

| Severity | Rule | Timing in the recommended action |
|---|---|---|
| High | CUSUM score ≥ 15 or temperature ≥ 10 °C above normal | Stop at the next safe point |
| Medium | CUSUM score ≥ 8 or temperature ≥ 5 °C above normal | At the next planned stop |
| Low | Anything else | At the next planned stop |

The action names the cause's usual fix: inspect and plan replacement of the bearing; check grease and seals, then relubricate; measure backlash and re-shim or replace the gear set; or review the payload and motion program and check for jams.

## How this differs from real condition monitoring

- **Sampling:** RoboTrack sends one vibration magnitude every 2 seconds. Real bearing diagnosis uses accelerometers sampled thousands of times per second, so that the frequencies at which each bearing component's damage strikes can be picked out of the spectrum. Motor current signature analysis is another common source.
- **Time scale:** real faults develop over days to months, not minutes, and thermal time constants are much longer.
- **Thresholds:** real thresholds come from the machine's own history and from standards such as ISO 20816, which sets vibration severity zones by machine class. RoboTrack's thresholds are design assumptions for the simulation.
- **Labels:** real fault labels come from maintenance records, which are incomplete and delayed. The simulator's labels are perfect and immediate.

[real-robot-data.md](real-robot-data.md) tests the same approach on a real robot arm, including how friction and a miscalibrated motor show up in its drives.
