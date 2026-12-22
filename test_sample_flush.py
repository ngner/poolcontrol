"""Sample flush window boundaries. No GPIO."""

from datetime import datetime
from zoneinfo import ZoneInfo

from sample_flush import in_sample_flush, load_sample_flush, parse_hhmm

TZ = ZoneInfo("Australia/Melbourne")
TIMES = [parse_hhmm(t) for t in ("10:00", "12:00", "14:00", "16:00")]
DURATION = 2


def at(hour, minute, second=0):
    return datetime(2026, 12, 22, hour, minute, second, tzinfo=TZ)


def test_inside_each_window_start():
    for hour in (10, 12, 14, 16):
        assert in_sample_flush(at(hour, 0, 0), TIMES, DURATION) is True


def test_inside_window_near_end():
    assert in_sample_flush(at(10, 1, 59), TIMES, DURATION) is True


def test_outside_before_and_at_end():
    assert in_sample_flush(at(9, 59, 59), TIMES, DURATION) is False
    assert in_sample_flush(at(10, 2, 0), TIMES, DURATION) is False
    assert in_sample_flush(at(11, 0, 0), TIMES, DURATION) is False


def test_all_four_start_times_end_boundary():
    for hour in (10, 12, 14, 16):
        assert in_sample_flush(at(hour, 1, 59), TIMES, DURATION) is True
        assert in_sample_flush(at(hour, 2, 0), TIMES, DURATION) is False


def test_load_defaults_when_missing():
    duration, times = load_sample_flush({})
    assert duration == 2
    assert times == TIMES


def test_load_from_control_cfg():
    duration, times = load_sample_flush(
        {"sampleFlush": {"durationMinutes": 3, "times": ["09:30"]}}
    )
    assert duration == 3
    assert times == [(9, 30)]
