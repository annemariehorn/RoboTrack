"""Work-order rules: turn a stream of alert updates into a cause, severity and recommended action.

Pure functions, shared by the maintenance consumer and the offline evaluation.
"""
from uuid import NAMESPACE_URL, uuid5

CAUSES = {
    "bearing_wear": ("Bearing wear", "Inspect the {joint} reducer bearing and plan its replacement"),
    "lubrication_loss": ("Lubrication loss", "Check grease level and seals on {joint}, then relubricate"),
    "gear_backlash": ("Gear backlash", "Measure {joint} gear backlash; re-shim or replace the gear set"),
    "overload": ("Overload", "Review payload and motion program; check {joint} for jams or collisions"),
}
UNKNOWN = ("Unclassified", "Inspect {joint}; the pattern does not match a known fault")


def work_order_id(run_id, robot_id, joint_id, opened_sample):
    """Deterministic ID, so a redelivered "opened" alert never creates a second work order."""
    return str(uuid5(NAMESPACE_URL, f"robotrack/{run_id}/{robot_id}/{joint_id}/{opened_sample}"))


def add_votes(votes, probabilities):
    """Accumulate the classifier's fault-class probabilities over the life of an alert."""
    votes = dict(votes or {})
    for cls, p in (probabilities or {}).items():
        if cls != "none":
            votes[cls] = votes.get(cls, 0.0) + p
    return votes


def cause(votes):
    """(cause, confidence): the fault class with the most probability mass, and its share."""
    total = sum((votes or {}).values())
    if total <= 0:
        return None, None
    best = max(votes, key=votes.get)
    return best, votes[best] / total


def severity(peak_score, peak_temperature_excess):
    if peak_score >= 15 or peak_temperature_excess >= 10:
        return "High"
    if peak_score >= 8 or peak_temperature_excess >= 5:
        return "Medium"
    return "Low"


def action(fault, level, joint_id):
    _, text = CAUSES.get(fault, UNKNOWN)
    timing = "Stop at the next safe point. " if level == "High" else "At the next planned stop: "
    text = text.format(joint=joint_id)
    return timing + (text[0].lower() + text[1:] if level != "High" else text) + "."


def label(fault):
    return CAUSES.get(fault, UNKNOWN)[0]
