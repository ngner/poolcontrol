"""Planner tests. No GPIO."""

from datetime import datetime
from zoneinfo import ZoneInfo

import yaml

from schedule import (
    catalog_errors,
    merge_desired,
    plan,
    relay_targets,
    validation_errors,
)

TZ = ZoneInfo("Australia/Melbourne")
SPEEDS = ["low", "medium", "high"]


def at(day, hour, minute):
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def schedule(percent=30, days=None, start="11:00", end="14:00", speed="medium"):
    return {
        "timezone": "Australia/Melbourne",
        "version": 7,
        "circulation": {
            "windows": [
                {
                    "days": days or ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
                    "start": start,
                    "end": end,
                    "speed": speed,
                }
            ]
        },
        "chlorinator": {"percentOf": "circulation", "percent": percent, "placement": "start"},
    }


def manual(circulation="schedule", chlorinator="schedule", speed=None):
    body = {
        "circulation": {"mode": circulation},
        "chlorinator": {"mode": chlorinator},
    }
    if speed is not None:
        body["circulation"]["speed"] = speed
    return body


def test_before_window_is_off():
    result = plan(schedule(), manual(), at(21, 10, 59), SPEEDS)
    assert result["circulation"]["effective"] == "off"
    assert result["chlorinator"]["effective"] == "off"


def test_start_of_window_runs_medium_and_chlorinator():
    result = plan(schedule(), manual(), at(21, 11, 0), SPEEDS)
    assert result["circulation"]["effective"] == "medium"
    assert result["circulation"]["source"] == "schedule"
    assert result["chlorinator"]["effective"] == "on"
    assert result["chlorinator"]["reason"] == "start-block"
    assert result["scheduleVersion"] == 7


def test_chlorinator_block_ends_at_54_minutes():
    on = plan(schedule(), manual(), at(21, 11, 53), SPEEDS)
    off = plan(schedule(), manual(), at(21, 11, 54), SPEEDS)
    assert on["chlorinator"]["effective"] == "on"
    assert off["chlorinator"]["effective"] == "off"
    assert off["chlorinator"]["reason"] == "outside-block"
    assert off["circulation"]["effective"] == "medium"


def test_window_end_stops_circulation():
    running = plan(schedule(), manual(), at(21, 13, 59), SPEEDS)
    stopped = plan(schedule(), manual(), at(21, 14, 0), SPEEDS)
    assert running["circulation"]["effective"] == "medium"
    assert stopped["circulation"]["effective"] == "off"
    assert stopped["chlorinator"]["effective"] == "off"


def test_wrong_weekday_stays_off():
    moment = at(22, 12, 0)
    result = plan(schedule(days=["mon"]), manual(), moment, SPEEDS)
    assert moment.weekday() == 1
    assert result["circulation"]["effective"] == "off"


def test_zero_percent_leaves_chlorinator_off():
    result = plan(schedule(percent=0), manual(), at(21, 11, 10), SPEEDS)
    assert result["circulation"]["effective"] == "medium"
    assert result["chlorinator"]["effective"] == "off"
    assert result["chlorinator"]["reason"] == "below-minimum"


def test_one_hundred_percent_follows_the_whole_window():
    middle = plan(schedule(percent=100), manual(), at(21, 13, 0), SPEEDS)
    end = plan(schedule(percent=100), manual(), at(21, 14, 0), SPEEDS)
    assert middle["chlorinator"]["effective"] == "on"
    assert end["circulation"]["effective"] == "off"


def test_short_block_does_not_click_the_cell():
    result = plan(schedule(percent=100, start="11:00", end="11:01"), manual(), at(21, 11, 0), SPEEDS)
    assert result["circulation"]["effective"] == "medium"
    assert result["chlorinator"]["effective"] == "off"
    assert result["chlorinator"]["reason"] == "below-minimum"


def test_manual_off_during_window_holds_over_schedule():
    result = plan(schedule(), manual(circulation="off"), at(21, 11, 30), SPEEDS)
    assert result["circulation"]["effective"] == "off"
    assert result["circulation"]["source"] == "manual"
    assert result["circulation"]["reason"] == "manual-off"
    assert result["scheduleWould"]["circulation"] == "medium"
    assert result["scheduleWould"]["chlorinator"] == "on"
    assert result["chlorinator"]["effective"] == "off"
    assert result["chlorinator"]["reason"] == "waiting-for-flow"


def test_manual_on_at_night_uses_requested_speed():
    result = plan(schedule(), manual(circulation="on", speed="high"), at(21, 22, 0), SPEEDS)
    assert result["circulation"]["effective"] == "high"
    assert result["circulation"]["source"] == "manual"
    assert result["scheduleWould"]["circulation"] == "off"
    assert result["chlorinator"]["effective"] == "off"


def test_chlorinator_manual_on_waits_for_flow():
    result = plan(schedule(), manual(chlorinator="on"), at(21, 22, 0), SPEEDS)
    assert result["circulation"]["effective"] == "off"
    assert result["chlorinator"]["effective"] == "off"
    assert result["chlorinator"]["source"] == "interlock"
    assert result["chlorinator"]["reason"] == "waiting-for-flow"


def test_chlorinator_manual_on_while_pump_is_on():
    result = plan(
        schedule(),
        manual(circulation="on", chlorinator="on", speed="low"),
        at(21, 22, 0),
        SPEEDS,
    )
    assert result["circulation"]["effective"] == "low"
    assert result["chlorinator"]["effective"] == "on"
    assert result["chlorinator"]["source"] == "manual"


def test_overnight_window_start_block():
    body = schedule(percent=30, start="22:00", end="02:00", days=["mon"])
    during = plan(body, manual(), at(21, 22, 30), SPEEDS)
    after_block = plan(body, manual(), at(21, 23, 12), SPEEDS)
    after_midnight = plan(body, manual(), at(22, 1, 0), SPEEDS)
    done = plan(body, manual(), at(22, 2, 0), SPEEDS)
    assert during["circulation"]["effective"] == "medium"
    assert during["chlorinator"]["effective"] == "on"
    assert after_block["circulation"]["effective"] == "medium"
    assert after_block["chlorinator"]["effective"] == "off"
    assert after_midnight["circulation"]["effective"] == "medium"
    assert after_midnight["chlorinator"]["effective"] == "off"
    assert done["circulation"]["effective"] == "off"


def test_overlapping_windows_are_rejected():
    body = schedule()
    body["circulation"]["windows"].append(
        {"days": ["mon"], "start": "13:00", "end": "15:00", "speed": "low"}
    )
    errors = validation_errors(body, SPEEDS)
    assert errors
    result = plan(body, manual(), at(21, 13, 30), SPEEDS)
    assert result["circulation"]["effective"] == "off"
    assert result["circulation"]["reason"] == "invalid-schedule"


def test_touching_windows_are_allowed():
    body = schedule(days=["mon"], end="13:00")
    body["circulation"]["windows"].append(
        {"days": ["mon"], "start": "13:00", "end": "15:00", "speed": "low"}
    )
    assert validation_errors(body, SPEEDS) == []


def test_unknown_speed_is_rejected():
    assert validation_errors(schedule(speed="turbo"), SPEEDS)


def test_merge_keeps_previous_section_when_patch_is_invalid():
    current_schedule = schedule()
    current_manual = manual()
    updated_schedule, updated_manual, errors = merge_desired(
        current_schedule,
        current_manual,
        {"schedule": {"timezone": "Australia/Melbourne"}, "manual": {"circulation": {"mode": "off"}}},
        SPEEDS,
    )
    assert errors
    assert updated_schedule == current_schedule
    assert updated_manual["circulation"]["mode"] == "off"
    assert updated_manual["chlorinator"]["mode"] == "schedule"


def test_relay_targets_one_speed_or_stop():
    # Verified HAT map: low=3(~40%), medium=4(~80%), high=2(~100%), stop=1.
    catalog = {
        "speeds": {"low": 3, "medium": 4, "high": 2},
        "stopRelay": 1,
        "chlorinatorRelay": 8,
        "stopHeld": True,
    }
    running = plan(schedule(), manual(), at(21, 11, 10), SPEEDS)
    stopped = plan(schedule(), manual(), at(21, 10, 0), SPEEDS)
    assert relay_targets(catalog, running) == {2: False, 3: False, 4: True, 1: False, 8: True}
    assert relay_targets(catalog, stopped) == {2: False, 3: False, 4: False, 1: True, 8: False}


def test_relay_targets_leave_stop_off_when_not_held():
    catalog = {
        "speeds": {"low": 3, "medium": 4, "high": 2},
        "stopRelay": 1,
        "chlorinatorRelay": 8,
        "stopHeld": False,
    }
    stopped = plan(schedule(), manual(), at(21, 10, 0), SPEEDS)
    assert relay_targets(catalog, stopped) == {2: False, 3: False, 4: False, 1: False, 8: False}


def test_december_21_2026_is_monday():
    assert at(21, 11, 0).weekday() == 0


def test_factory_yaml_schedule_is_valid():
    with open("poolControl.yaml", encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    circulation = config["equipment"]["circulation"]
    catalog = {
        "speeds": circulation["speeds"],
        "stopRelay": circulation["stopRelay"],
        "chlorinatorRelay": config["equipment"]["chlorinator"]["relay"],
        "stopHeld": circulation["stopHeld"],
    }
    assert catalog_errors(catalog) == []
    assert validation_errors(config["schedule"], list(catalog["speeds"])) == []
