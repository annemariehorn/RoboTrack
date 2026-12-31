"""Nightly model-health scoring and data-quality grading (no database or Prefect needed)."""
from datetime import date, datetime, timedelta, timezone

from robotrack import health

DAY = date(2026, 12, 19)
START, END = health.day_bounds(DAY)
RUN = "run-1"


def at(minutes):
    return START + timedelta(minutes=minutes)


def episode(fault, start_min, end_min, joint="J2", robot="ROBOT-01", run=RUN):
    return {"run_id": run, "robot_id": robot, "joint_id": joint, "fault": fault,
            "started": at(start_min), "ended": at(end_min)}


def order(oid, minute, cause, joint="J2", robot="ROBOT-01", run=RUN):
    return {"id": oid, "run_id": run, "robot_id": robot, "joint_id": joint, "opened_at": at(minute), "cause": cause}


def rows(episodes, orders):
    return {r["fault"]: r for r in health.score(episodes, orders, START, END)}


def test_day_bounds_are_utc_midnights():
    assert START == datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert END - START == timedelta(days=1)


def test_caught_with_right_cause_and_delay():
    r = rows([episode("bearing_wear", 60, 63)], [order("a", 60.5, "bearing_wear")])
    assert (r["bearing_wear"]["faults"], r["bearing_wear"]["caught"], r["bearing_wear"]["cause_correct"]) == (1, 1, 1)
    assert r["bearing_wear"]["median_seconds"] == 30
    assert r["all"]["false_work_orders"] == 0


def test_wrong_cause_still_counts_as_caught():
    r = rows([episode("lubrication_loss", 60, 64)], [order("a", 61, "bearing_wear")])
    assert (r["lubrication_loss"]["caught"], r["lubrication_loss"]["cause_correct"]) == (1, 0)


def test_alert_just_after_the_fault_ends_counts_within_grace():
    grace_min = health.GRACE.total_seconds() / 60
    r = rows([episode("overload", 60, 61)], [order("a", 61 + grace_min * 0.9, "overload")])
    assert r["overload"]["caught"] == 1 and r["all"]["false_work_orders"] == 0


def test_alert_too_late_is_a_miss_and_a_false_work_order():
    grace_min = health.GRACE.total_seconds() / 60
    r = rows([episode("overload", 60, 61)], [order("a", 61 + grace_min + 1, "overload")])
    assert r["overload"]["caught"] == 0 and r["all"]["false_work_orders"] == 1


def test_alert_on_another_joint_or_run_does_not_count():
    r = rows([episode("gear_backlash", 60, 63)],
             [order("a", 61, "gear_backlash", joint="J3"), order("b", 61, "gear_backlash", run="run-2")])
    assert r["gear_backlash"]["caught"] == 0 and r["all"]["false_work_orders"] == 2


def test_fault_from_the_previous_day_is_not_scored_but_its_order_is_not_false():
    r = rows([episode("bearing_wear", -3, 2)], [order("a", 1, "bearing_wear")])
    assert r["all"]["faults"] == 0 and r["all"]["false_work_orders"] == 0


def test_order_after_midnight_for_a_fault_late_in_the_day_is_counted():
    r = rows([episode("overload", 24 * 60 - 1, 24 * 60 + 2)], [order("a", 24 * 60 + 0.5, "overload")])
    assert r["overload"]["caught"] == 1                     # the order falls outside the day, still matched
    assert r["all"]["false_work_orders"] == 0               # and it isn't the day's false work order either


def test_first_of_several_orders_sets_the_delay():
    r = rows([episode("bearing_wear", 60, 70)], [order("b", 65, "overload"), order("a", 61, "bearing_wear")])
    assert r["bearing_wear"]["caught"] == 1 and r["bearing_wear"]["cause_correct"] == 1
    assert r["bearing_wear"]["median_seconds"] == 60


def test_totals_add_up_across_fault_types():
    eps = [episode("bearing_wear", 10, 12), episode("overload", 20, 21, joint="J4"), episode("gear_backlash", 30, 33)]
    ords = [order("a", 10.5, "bearing_wear"), order("b", 20.25, "gear_backlash", joint="J4"), order("c", 300, "none")]
    r = rows(eps, ords)
    assert (r["all"]["faults"], r["all"]["caught"], r["all"]["cause_correct"], r["all"]["false_work_orders"]) == (3, 2, 1, 1)
    assert r["all"]["median_seconds"] == 22.5
    assert set(r) == set(health.FAULTS) | {"all"}


def test_grades_and_lag_check():
    assert health.grade(0.995, lambda v: v >= 0.99, lambda v: v >= 0.9) == "pass"
    assert health.grade(0.95, lambda v: v >= 0.99, lambda v: v >= 0.9) == "warn"
    assert health.grade(0.5, lambda v: v >= 0.99, lambda v: v >= 0.9) == "fail"
    per_minute = 24 * 60 / health.INTERVAL
    assert health.lag_check({"robotrack-storage-v1": 3, "robotrack-analytics-v1": 7})[1] == "pass"
    assert health.lag_check({"robotrack-storage-v1": per_minute * 5})[1] == "warn"
    assert health.lag_check({"robotrack-storage-v1": per_minute * 20})[1] == "fail"


def test_gap_detail_says_when_where_and_why():
    from datetime import datetime, timezone
    began = datetime(2026, 12, 29, 0, 30, 41, tzinfo=timezone.utc)
    stalled = {"gap": 72.0, "began": began, "robot_id": "ROBOT-02", "joint_id": "J3", "restarted": False, "pauses": 1}
    assert health.gap_detail(stalled) == ("longest silence on any joint: 72 s, from 00:30:41 UTC on ROBOT-02 J3 "
                                          "(no restart, the stream stalled); 1 pause over 10 s that day")
    assert "the simulation restarted" in health.gap_detail(stalled | {"restarted": True, "pauses": 3})
    assert health.gap_detail(stalled | {"gap": 4.0}) == "longest silence on any joint: 4 s"
    assert health.gap_detail(None) == "longest silence on any joint: 0 s"


class FakeDB:
    def __init__(self, done, first):
        self.done, self.first = done, first

    def execute(self, sql, params=None):
        rows = [{"day": d} for d in self.done] if "model_health_daily" in sql else [{"d": self.first}]
        return type("Result", (), {"fetchall": lambda s: rows, "fetchone": lambda s: rows[0]})()


def test_catch_up_skips_reported_days_and_days_before_work_orders():
    today = date(2026, 12, 20)
    db = FakeDB(done=[date(2026, 12, 18)], first=date(2026, 12, 15))
    assert health.days_to_report(db, today) == [date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 19)]
    assert health.days_to_report(FakeDB(done=[], first=None), today) == []
