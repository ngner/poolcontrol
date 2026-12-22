"""Circulation schedule, chlorinator duty, and manual latches.

This module does not touch GPIO. TempControl is the only process that
energizes relays; it calls plan() and relay_targets().
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MODES = ("on", "off", "schedule")
MINUTES_PER_DAY = 24 * 60


def default_manual():
    return {
        "circulation": {"mode": "schedule"},
        "chlorinator": {"mode": "schedule"},
    }


def validation_errors(schedule, speeds):
    """Return human-readable problems. An empty list means the document is usable."""
    errors = []
    if not isinstance(schedule, dict):
        return ["schedule must be an object"]
    allowed = {"timezone", "version", "circulation", "chlorinator"}
    errors.extend(_unknown(schedule, allowed, "schedule"))
    errors.extend(_timezone_errors(schedule.get("timezone")))
    errors.extend(_version_errors(schedule.get("version")))
    errors.extend(_circulation_errors(schedule.get("circulation"), speeds))
    errors.extend(_chlorinator_errors(schedule.get("chlorinator")))
    circulation = schedule.get("circulation")
    if isinstance(circulation, dict) and isinstance(circulation.get("windows"), list):
        errors.extend(_overlap_errors(circulation["windows"]))
    return errors


def manual_errors(manual, speeds):
    if manual is None:
        return []
    if not isinstance(manual, dict):
        return ["manual must be an object"]
    errors = _unknown(manual, {"circulation", "chlorinator"}, "manual")
    known = set(speeds)
    for load in ("circulation", "chlorinator"):
        if load not in manual:
            continue
        entry = manual[load]
        if not isinstance(entry, dict):
            errors.append("{0} latch must be an object".format(load))
            continue
        errors.extend(_unknown(entry, {"mode", "speed"}, load))
        mode = entry.get("mode")
        if mode not in MODES:
            errors.append("{0} mode must be on, off, or schedule".format(load))
            continue
        if load == "circulation" and mode == "on" and entry.get("speed") not in known:
            errors.append("circulation on requires a known speed")
    return errors


def merge_desired(schedule, manual, state, speeds):
    """Apply a shadow fragment. An invalid section leaves that section unchanged."""
    manual = manual or default_manual()
    errors = []
    updated_schedule = schedule
    updated_manual = manual
    if not isinstance(state, dict):
        return schedule, manual, ["shadow state must be an object"]
    if "schedule" in state:
        section_errors = validation_errors(state.get("schedule"), speeds)
        if section_errors:
            errors.extend(section_errors)
        else:
            updated_schedule = state["schedule"]
    if "manual" in state and state.get("manual") is not None:
        merged = dict(manual)
        patch = state["manual"]
        if not isinstance(patch, dict):
            errors.append("manual must be an object")
        else:
            for load, value in patch.items():
                if value is None:
                    merged.pop(load, None)
                else:
                    merged[load] = value
            section_errors = manual_errors(merged, speeds)
            if section_errors:
                errors.extend(section_errors)
            else:
                updated_manual = merged
    return updated_schedule, updated_manual, errors


def plan(schedule, manual, now_local, speeds, minimum_chlorinator_seconds=120):
    """Resolve the effective circulation speed and chlorinator output."""
    if validation_errors(schedule, speeds):
        return _invalid_plan()
    if manual_errors(manual, speeds):
        manual = default_manual()
    manual = manual or default_manual()
    now_local = _in_schedule_zone(schedule, now_local)
    would_circulation, would_chlorinator, chlorinator_reason = _schedule_outputs(
        schedule, now_local, minimum_chlorinator_seconds
    )
    circulation = _apply_circulation_latch(would_circulation, manual.get("circulation"))
    chlorinator = _apply_chlorinator_latch(
        would_chlorinator, chlorinator_reason, circulation["effective"], manual.get("chlorinator")
    )
    return {
        "scheduleVersion": schedule.get("version"),
        "circulation": circulation,
        "chlorinator": chlorinator,
        "scheduleWould": {
            "circulation": would_circulation,
            "chlorinator": "on" if would_chlorinator else "off",
        },
    }


def relay_targets(catalog, outputs):
    """Map a plan onto relay channels. True means the relay should be energized."""
    speeds = catalog["speeds"]
    targets = {channel: False for channel in speeds.values()}
    stop = catalog["stopRelay"]
    cell = catalog["chlorinatorRelay"]
    targets[stop] = False
    targets[cell] = outputs["chlorinator"]["effective"] == "on"
    speed = outputs["circulation"]["effective"]
    if speed in speeds:
        targets[speeds[speed]] = True
    elif catalog.get("stopHeld", False):
        targets[stop] = True
    return targets


def catalog_errors(catalog):
    if not isinstance(catalog, dict):
        return ["equipment catalog must be an object"]
    speeds = catalog.get("speeds")
    if not isinstance(speeds, dict) or not speeds:
        return ["equipment catalog needs at least one speed"]
    channels = list(speeds.values())
    for name in ("stopRelay", "chlorinatorRelay"):
        if not isinstance(catalog.get(name), int) or isinstance(catalog.get(name), bool):
            return ["{0} must be a relay channel".format(name)]
        channels.append(catalog[name])
    if any(not isinstance(channel, int) or isinstance(channel, bool) or channel < 1 or channel > 8 for channel in channels):
        return ["relay channels must be integers from 1 to 8"]
    if len(channels) != len(set(channels)):
        return ["speed, stop, and chlorinator relays must be different channels"]
    return []


def _schedule_outputs(schedule, now_local, minimum_chlorinator_seconds):
    match = _active_window(schedule, now_local)
    if match is None:
        return "off", False, "outside-window"
    start_dt, end_dt, window = match
    duration = (end_dt - start_dt).total_seconds()
    percent = schedule["chlorinator"]["percent"]
    block_seconds = duration * float(percent) / 100.0
    if block_seconds < minimum_chlorinator_seconds:
        return window["speed"], False, "below-minimum"
    block_end = start_dt + timedelta(seconds=block_seconds)
    if now_local < block_end:
        return window["speed"], True, "start-block"
    return window["speed"], False, "outside-block"


def _active_window(schedule, now_local):
    found = None
    for window in schedule["circulation"]["windows"]:
        occurrence = _occurrence(window, now_local)
        if occurrence is None:
            continue
        start_dt, end_dt = occurrence
        found = (start_dt, end_dt, window)
        break
    return found


def _occurrence(window, now_local):
    start_min = _minutes(window["start"])
    end_min = _minutes(window["end"])
    if start_min is None or end_min is None or start_min == end_min:
        return None
    if end_min > start_min:
        duration = end_min - start_min
    else:
        duration = (MINUTES_PER_DAY - start_min) + end_min
    for offset in (0, -1):
        day = now_local.date() + timedelta(days=offset)
        if WEEKDAYS[day.weekday()] not in window["days"]:
            continue
        hour, minute = divmod(start_min, 60)
        start_dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now_local.tzinfo)
        end_dt = start_dt + timedelta(minutes=duration)
        if start_dt <= now_local < end_dt:
            return start_dt, end_dt
    return None


def _apply_circulation_latch(would, latch):
    latch = latch or {"mode": "schedule"}
    mode = latch.get("mode", "schedule")
    if mode == "on":
        return {"effective": latch["speed"], "source": "manual", "reason": "manual-on"}
    if mode == "off":
        return {"effective": "off", "source": "manual", "reason": "manual-off"}
    reason = "in-window" if would != "off" else "outside-window"
    return {"effective": would, "source": "schedule", "reason": reason}


def _apply_chlorinator_latch(would_on, schedule_reason, circulation_effective, latch):
    latch = latch or {"mode": "schedule"}
    mode = latch.get("mode", "schedule")
    if mode == "on":
        wanted = True
        source = "manual"
        reason = "manual-on"
    elif mode == "off":
        wanted = False
        source = "manual"
        reason = "manual-off"
    else:
        wanted = would_on
        source = "schedule"
        reason = schedule_reason
    if circulation_effective == "off" and wanted:
        return {"effective": "off", "source": "interlock", "reason": "waiting-for-flow"}
    return {"effective": "on" if wanted else "off", "source": source, "reason": reason}


def _invalid_plan():
    off = {"effective": "off", "source": "none", "reason": "invalid-schedule"}
    return {
        "scheduleVersion": None,
        "circulation": dict(off),
        "chlorinator": dict(off),
        "scheduleWould": {"circulation": "off", "chlorinator": "off"},
    }


def _in_schedule_zone(schedule, now_local):
    zone = ZoneInfo(schedule["timezone"])
    if now_local.tzinfo is None:
        return now_local.replace(tzinfo=zone)
    return now_local.astimezone(zone)


def _circulation_errors(circulation, speeds):
    if not isinstance(circulation, dict):
        return ["circulation must be an object"]
    errors = _unknown(circulation, {"windows"}, "circulation")
    windows = circulation.get("windows")
    if not isinstance(windows, list):
        return errors + ["circulation.windows must be a list"]
    known = set(speeds)
    for index, window in enumerate(windows):
        label = "window {0}".format(index + 1)
        if not isinstance(window, dict):
            errors.append("{0} must be an object".format(label))
            continue
        errors.extend(_unknown(window, {"days", "start", "end", "speed"}, label))
        days = window.get("days")
        if not isinstance(days, list) or not days or any(day not in WEEKDAYS for day in days):
            errors.append("{0} needs weekdays mon through sun".format(label))
        elif len(days) != len(set(days)):
            errors.append("{0} lists a weekday more than once".format(label))
        start = _minutes(window.get("start"))
        end = _minutes(window.get("end"))
        if start is None or end is None:
            errors.append("{0} needs start and end as HH:MM".format(label))
        elif start == end:
            errors.append("{0} start and end must differ".format(label))
        if window.get("speed") not in known:
            errors.append("{0} speed is not in the equipment catalog".format(label))
    return errors


def _chlorinator_errors(chlorinator):
    if not isinstance(chlorinator, dict):
        return ["chlorinator must be an object"]
    errors = _unknown(chlorinator, {"percentOf", "percent", "placement"}, "chlorinator")
    if chlorinator.get("percentOf") != "circulation":
        errors.append("chlorinator percentOf must be circulation")
    if chlorinator.get("placement") != "start":
        errors.append("chlorinator placement must be start")
    percent = chlorinator.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or percent != percent or percent < 0 or percent > 100:
        errors.append("chlorinator percent must be from 0 to 100")
    return errors


def _overlap_errors(windows):
    by_day = {day: [] for day in WEEKDAYS}
    for window in windows:
        if not isinstance(window, dict):
            continue
        start = _minutes(window.get("start"))
        end = _minutes(window.get("end"))
        days = window.get("days")
        if start is None or end is None or start == end or not isinstance(days, list):
            continue
        for day in days:
            if day not in by_day:
                continue
            if end > start:
                by_day[day].append((start, end))
            else:
                by_day[day].append((start, MINUTES_PER_DAY))
                nxt = WEEKDAYS[(WEEKDAYS.index(day) + 1) % 7]
                by_day[nxt].append((0, end))
    for ranges in by_day.values():
        ranges.sort()
        for earlier, later in zip(ranges, ranges[1:]):
            if later[0] < earlier[1]:
                return ["circulation windows overlap"]
    return []


def _timezone_errors(name):
    if not isinstance(name, str) or not name:
        return ["timezone is required"]
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ["timezone is not a known zone"]
    return []


def _version_errors(version):
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return ["version must be an integer of 1 or more"]
    return []


def _minutes(value):
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return None
    hour, minute = value[:2], value[3:]
    if not (hour.isdigit() and minute.isdigit()):
        return None
    hour = int(hour)
    minute = int(minute)
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def _unknown(document, allowed, label):
    extra = sorted(set(document) - set(allowed))
    if not extra:
        return []
    return ["{0} has unknown fields: {1}".format(label, ", ".join(extra))]
