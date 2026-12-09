"""Pure schedule arithmetic (no I/O, no clock reads).

All instants are timezone-aware UTC datetimes. Wall-clock semantics
(cron, one-time local times, date-only start/end) are evaluated in the
schedule's IANA timezone, so daylight-saving transitions behave as
follows (verified by tests):

* cron, spring-forward gap: a wall time that does not exist (e.g.
  02:30 on the US spring-forward day) fires at the next valid instant
  produced by croniter's tz-aware iteration (the day is *not* skipped).
* cron, fall-back overlap: a fixed-hour expression (e.g. ``30 1 * * *``)
  whose wall time occurs twice fires once (first occurrence). Expressions
  with a wildcard hour field (``*`` / ``*/n``, e.g. hourly) keep firing on
  every real occurrence, matching Vixie cron semantics.
* interval schedules are absolute durations anchored on a UTC instant,
  so they are unaffected by DST.
* one-time local times in a gap resolve per PEP 495 (fold=0).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

SCHEDULE_TYPES = ("once", "interval", "cron")


class ScheduleError(ValueError):
    """Raised for an invalid schedule configuration."""


def get_zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ScheduleError(f"Unknown timezone '{name}'") from exc


def parse_instant(
    value: Any, tz: ZoneInfo, *, end_of_day: bool = False
) -> datetime:
    """Parse an ISO-8601 date/datetime. Naive values are interpreted in
    `tz`; date-only values mean start-of-day (or end-of-day when
    `end_of_day`). Returns an aware UTC datetime."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            if len(text) == 10:
                d = date.fromisoformat(text)
                parsed = datetime.combine(d, time.max if end_of_day else time.min)
            else:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ScheduleError(f"Invalid date/time '{value}'") from exc
    else:
        raise ScheduleError(f"Invalid date/time '{value}'")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(UTC)


def _cron_next(expression: str, after: datetime, tz: ZoneInfo) -> datetime:
    local_after = after.astimezone(tz)
    hour_field = expression.split()[1]
    wildcard_hour = hour_field == "*" or hour_field.startswith("*/")
    itr = croniter(expression, local_after)
    for _ in range(4):
        nxt = itr.get_next(datetime)
        if nxt.tzinfo is None:  # pragma: no cover - defensive
            nxt = nxt.replace(tzinfo=tz)
        # `fold == 1` marks the repeated (second) pass through an
        # ambiguous wall time after a fall-back transition.
        if wildcard_hour or nxt.astimezone(tz).fold == 0:
            return nxt.astimezone(UTC)
    return nxt.astimezone(UTC)  # pragma: no cover - defensive


def validate_cron(expression: Any) -> None:
    if not isinstance(expression, str) or not expression.strip():
        raise ScheduleError("cronExpression is required")
    fields = expression.split()
    if len(fields) != 5:
        raise ScheduleError("cronExpression must have exactly 5 fields (minute hour day month weekday)")
    if not croniter.is_valid(expression):
        raise ScheduleError(f"Invalid cron expression '{expression}'")


def compute_next_run(
    config: dict[str, Any],
    *,
    after: datetime,
    anchor: datetime | None = None,
) -> datetime | None:
    """Next fire instant strictly after `after`, honouring start/end
    dates. `anchor` is the reference instant for interval schedules that
    have no explicit `startDate` (normally the trigger's creation time).
    Returns None when the schedule has no further occurrences."""
    if after.tzinfo is None:
        raise ScheduleError("`after` must be timezone-aware")
    after = after.astimezone(UTC)
    tz = get_zone(config.get("timezone"))
    kind = config.get("scheduleType")

    start = (
        parse_instant(config["startDate"], tz)
        if config.get("startDate")
        else None
    )
    end = (
        parse_instant(config["endDate"], tz, end_of_day=True)
        if config.get("endDate")
        else None
    )

    candidate: datetime | None
    if kind == "once":
        run_at = parse_instant(config.get("runAt"), tz)
        candidate = run_at if run_at > after else None
    elif kind == "interval":
        seconds = int(config.get("intervalSeconds") or 0)
        if seconds <= 0:
            raise ScheduleError("intervalSeconds must be positive")
        base = start or anchor
        if base is None:
            raise ScheduleError("interval schedules need an anchor instant")
        base = base.astimezone(UTC)
        if start is not None and after < start:
            candidate = start
        else:
            if start is not None:
                # first run exactly at start, then every interval
                steps = int((after - base).total_seconds() // seconds) + 1
            else:
                steps = int((after - base).total_seconds() // seconds) + 1
            candidate = base + timedelta(seconds=seconds * max(steps, 1))
    elif kind == "cron":
        validate_cron(config.get("cronExpression"))
        search_from = after
        if start is not None and start - timedelta(microseconds=1) > after:
            search_from = start - timedelta(microseconds=1)
        candidate = _cron_next(config["cronExpression"], search_from, tz)
    else:
        raise ScheduleError(f"Unknown scheduleType '{kind}'")

    if candidate is None:
        return None
    if start is not None and candidate < start:
        return None if kind == "once" else compute_next_run(
            config, after=start - timedelta(microseconds=1), anchor=anchor
        )
    if end is not None and candidate > end:
        return None
    return candidate


def preview_runs(
    config: dict[str, Any],
    *,
    now: datetime,
    count: int = 5,
    anchor: datetime | None = None,
) -> list[datetime]:
    out: list[datetime] = []
    cursor = now
    for _ in range(count):
        nxt = compute_next_run(config, after=cursor, anchor=anchor or now)
        if nxt is None:
            break
        out.append(nxt)
        cursor = nxt
    return out
