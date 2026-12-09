"""Pure schedule arithmetic: one-time, interval, cron, timezone, DST."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.schedule_calc import ScheduleError, compute_next_run, preview_runs
from app.services.trigger_config import (
    TriggerConfigError,
    validate_schedule_config,
    validate_webhook_config,
)

NY = ZoneInfo("America/New_York")


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_once_in_future_then_exhausted():
    cfg = {"scheduleType": "once", "runAt": "2030-01-01T10:00:00", "timezone": "Europe/London"}
    nxt = compute_next_run(cfg, after=utc(2029, 12, 31))
    assert nxt == utc(2030, 1, 1, 10)  # London in winter == UTC
    assert compute_next_run(cfg, after=nxt) is None


def test_once_local_time_uses_timezone():
    cfg = {"scheduleType": "once", "runAt": "2030-07-01T10:00:00", "timezone": "America/New_York"}
    assert compute_next_run(cfg, after=utc(2030, 1, 1)) == utc(2030, 7, 1, 14)


def test_interval_anchored_and_stable():
    anchor = utc(2026, 1, 1, 0, 0)
    cfg = {"scheduleType": "interval", "intervalSeconds": 600, "timezone": "UTC"}
    first = compute_next_run(cfg, after=utc(2026, 1, 1, 0, 3), anchor=anchor)
    assert first == utc(2026, 1, 1, 0, 10)
    assert compute_next_run(cfg, after=first, anchor=anchor) == utc(2026, 1, 1, 0, 20)
    # Coalescing after downtime: next slot after "now", on the anchor grid.
    assert compute_next_run(cfg, after=utc(2026, 1, 1, 5, 7), anchor=anchor) == utc(2026, 1, 1, 5, 10)


def test_interval_with_start_date_first_run_at_start():
    cfg = {
        "scheduleType": "interval",
        "intervalSeconds": 3600,
        "timezone": "UTC",
        "startDate": "2026-06-01T08:00:00Z",
    }
    assert compute_next_run(cfg, after=utc(2026, 5, 1), anchor=utc(2026, 1, 1)) == utc(2026, 6, 1, 8)
    assert compute_next_run(cfg, after=utc(2026, 6, 1, 8), anchor=utc(2026, 1, 1)) == utc(2026, 6, 1, 9)


def test_cron_basic_and_timezone():
    cfg = {"scheduleType": "cron", "cronExpression": "0 9 * * MON", "timezone": "Asia/Tokyo"}
    nxt = compute_next_run(cfg, after=utc(2026, 12, 8))  # Tuesday
    assert nxt == utc(2026, 12, 14, 0)  # Mon 09:00 JST == 00:00 UTC
    assert nxt.astimezone(ZoneInfo("Asia/Tokyo")).hour == 9


def test_cron_start_and_end_dates():
    cfg = {
        "scheduleType": "cron",
        "cronExpression": "0 12 * * *",
        "timezone": "UTC",
        "startDate": "2026-03-10",
        "endDate": "2026-03-11",
    }
    first = compute_next_run(cfg, after=utc(2026, 3, 1))
    assert first == utc(2026, 3, 10, 12)
    second = compute_next_run(cfg, after=first)
    assert second == utc(2026, 3, 11, 12)  # endDate is inclusive (end of day)
    assert compute_next_run(cfg, after=second) is None


def test_dst_spring_forward_gap_does_not_skip_the_day():
    cfg = {"scheduleType": "cron", "cronExpression": "30 2 * * *", "timezone": "America/New_York"}
    runs = preview_runs(cfg, now=utc(2026, 3, 7, 12), count=3)
    local = [r.astimezone(NY) for r in runs]
    assert [d.day for d in local] == [8, 9, 10]  # March 8 (nonexistent 02:30) still fires
    assert local[0].hour == 3  # shifted to first valid instant
    assert local[1].hour == 2 and local[2].hour == 2


def test_dst_fall_back_fixed_hour_fires_once():
    cfg = {"scheduleType": "cron", "cronExpression": "30 1 * * *", "timezone": "America/New_York"}
    runs = preview_runs(cfg, now=utc(2026, 10, 31, 12), count=3)
    local = [r.astimezone(NY) for r in runs]
    assert [d.day for d in local] == [1, 2, 3]  # Nov 1 01:30 only once
    assert all(d.hour == 1 and d.minute == 30 for d in local)


def test_dst_fall_back_hourly_cron_keeps_every_real_hour():
    cfg = {"scheduleType": "cron", "cronExpression": "0 * * * *", "timezone": "America/New_York"}
    runs = preview_runs(cfg, now=utc(2026, 11, 1, 3, 30), count=4)
    gaps = {(b - a) for a, b in zip(runs, runs[1:])}
    assert gaps == {timedelta(hours=1)}  # 01:00 EDT, 01:00 EST, 02:00 EST ...


def test_dst_daily_local_time_shifts_in_utc():
    cfg = {"scheduleType": "cron", "cronExpression": "0 9 * * *", "timezone": "America/New_York"}
    before, after = preview_runs(cfg, now=utc(2026, 3, 7, 15), count=2)
    assert before == utc(2026, 3, 8, 13)  # already EDT on Mar 8
    assert after == utc(2026, 3, 9, 13)
    pre = compute_next_run(cfg, after=utc(2026, 3, 6, 15))
    assert pre == utc(2026, 3, 7, 14)  # EST the day before


def test_invalid_inputs():
    with pytest.raises(ScheduleError):
        compute_next_run({"scheduleType": "cron", "cronExpression": "nope", "timezone": "UTC"}, after=utc(2026, 1, 1))
    with pytest.raises(ScheduleError):
        compute_next_run({"scheduleType": "once", "runAt": "2030-01-01T00:00:00", "timezone": "Mars/Base"}, after=utc(2026, 1, 1))


def test_config_validation_rules():
    ok = validate_schedule_config({"scheduleType": "cron", "cronExpression": "*/5 * * * *", "timezone": "UTC"})
    assert ok["timezone"] == "UTC"
    legacy = validate_schedule_config({"cronExpression": "0 9 * * MON", "timezone": "UTC"})
    assert legacy["scheduleType"] == "cron"
    for bad in (
        {"scheduleType": "interval", "intervalSeconds": 5, "timezone": "UTC"},
        {"scheduleType": "cron", "cronExpression": "* * * *", "timezone": "UTC"},
        {"scheduleType": "cron", "cronExpression": "0 0 * * *", "timezone": "Nope/Zone"},
        {"scheduleType": "once", "timezone": "UTC"},
        {"scheduleType": "cron", "cronExpression": "0 0 * * *", "startDate": "2026-02-01", "endDate": "2026-01-01"},
        {"scheduleType": "weekly"},
    ):
        with pytest.raises(TriggerConfigError):
            validate_schedule_config(bad)
    with pytest.raises(TriggerConfigError):
        validate_schedule_config(
            {"scheduleType": "once", "runAt": "2000-01-01T00:00:00", "timezone": "UTC"}, require_future=True
        )


def test_webhook_config_validation():
    cfg = validate_webhook_config({"allowedMethods": ["post", "put"], "authMode": "secret"})
    assert cfg["allowedMethods"] == ["POST", "PUT"]
    for bad in (
        {"allowedMethods": ["TRACE"]},
        {"authMode": "none"},
        {"payloadSchema": {"type": "not-a-type"}},
        {"rateLimitPerMinute": 0},
    ):
        with pytest.raises(TriggerConfigError):
            validate_webhook_config(bad)
