"""Daytime heater-pump pulses to flush stagnant water past the pool sensor."""

DEFAULT_DURATION_MINUTES = 2
DEFAULT_TIMES = ("10:00", "12:00", "14:00", "16:00")


def parse_hhmm(value):
    """Parse 'HH:MM' into (hour, minute). Raises ValueError if invalid."""
    if not isinstance(value, str):
        raise ValueError("time must be a string")
    parts = value.split(":")
    if len(parts) != 2:
        raise ValueError("time must be HH:MM")
    hour = int(parts[0])
    minute = int(parts[1])
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError("time out of range")
    return hour, minute


def load_sample_flush(control_cfg):
    """Return (duration_minutes, [(hour, minute), ...]) from control config."""
    cfg = (control_cfg or {}).get("sampleFlush") or {}
    duration = cfg.get("durationMinutes", DEFAULT_DURATION_MINUTES)
    try:
        duration = int(duration)
    except (TypeError, ValueError):
        duration = DEFAULT_DURATION_MINUTES
    if duration < 0:
        duration = DEFAULT_DURATION_MINUTES

    raw_times = cfg.get("times", list(DEFAULT_TIMES))
    if not isinstance(raw_times, (list, tuple)) or len(raw_times) == 0:
        raw_times = list(DEFAULT_TIMES)

    times = []
    for item in raw_times:
        try:
            times.append(parse_hhmm(item))
        except (TypeError, ValueError):
            continue
    if not times:
        times = [parse_hhmm(t) for t in DEFAULT_TIMES]
    return duration, times


def in_sample_flush(now_local, times, duration_minutes):
    """True when local clock is in [start, start+duration) for any start time."""
    if duration_minutes <= 0 or not times:
        return False
    seconds_now = now_local.hour * 3600 + now_local.minute * 60 + now_local.second
    duration_seconds = duration_minutes * 60
    for hour, minute in times:
        start = hour * 3600 + minute * 60
        if start <= seconds_now < start + duration_seconds:
            return True
    return False
