"""Pure validation/normalisation of trigger configuration.

Used by (a) workflow publish validation of trigger *nodes* and (b) the
trigger management API, so both paths enforce identical rules. Config
keys are camelCase on purpose: they are the same keys the frontend
workflow builder writes into node `config`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from app.core.config import get_settings
from app.services.event_registry import get_event_definition
from app.services.schedule_calc import (
    SCHEDULE_TYPES,
    ScheduleError,
    compute_next_run,
    get_zone,
    parse_instant,
    validate_cron,
)

WEBHOOK_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
WEBHOOK_AUTH_MODES = ("signature", "secret")
MAX_PAYLOAD_SCHEMA_BYTES = 20_000
MAX_STATIC_INPUT_BYTES = 20_000


class TriggerConfigError(ValueError):
    pass


def validate_schedule_config(
    config: dict[str, Any], *, now: datetime | None = None, require_future: bool = False
) -> dict[str, Any]:
    """Returns the normalised config or raises TriggerConfigError."""
    if not isinstance(config, dict):
        raise TriggerConfigError("Schedule config must be an object")
    settings = get_settings()
    out = dict(config)
    kind = out.get("scheduleType")
    # Back-compat with the pre-M10 builder shape ({cronExpression, timezone}).
    if kind is None and out.get("cronExpression"):
        kind = out["scheduleType"] = "cron"
    if kind not in SCHEDULE_TYPES:
        raise TriggerConfigError(f"scheduleType must be one of {list(SCHEDULE_TYPES)}")

    try:
        tz = get_zone(out.get("timezone") or "UTC")
        out["timezone"] = out.get("timezone") or "UTC"
        if kind == "cron":
            validate_cron(out.get("cronExpression"))
        elif kind == "interval":
            seconds = out.get("intervalSeconds")
            if not isinstance(seconds, int) or isinstance(seconds, bool):
                raise TriggerConfigError("intervalSeconds must be an integer")
            if seconds < settings.scheduler_min_interval_seconds:
                raise TriggerConfigError(
                    f"intervalSeconds must be at least {settings.scheduler_min_interval_seconds}"
                )
        else:
            if not out.get("runAt"):
                raise TriggerConfigError("runAt is required for one-time schedules")
            run_at = parse_instant(out["runAt"], tz)
            if require_future and run_at <= (now or datetime.now(UTC)):
                raise TriggerConfigError("runAt must be in the future")
        start = parse_instant(out["startDate"], tz) if out.get("startDate") else None
        end = parse_instant(out["endDate"], tz, end_of_day=True) if out.get("endDate") else None
        if start and end and end < start:
            raise TriggerConfigError("endDate must not be before startDate")

        if kind == "cron":
            # Reject cron expressions that fire more often than the
            # configured minimum interval (e.g. a 6-field/second cron).
            base = now or datetime.now(UTC)
            first = compute_next_run(out, after=base)
            if first is not None:
                second = compute_next_run(out, after=first)
                if second is not None and (second - first).total_seconds() < settings.scheduler_min_interval_seconds:
                    raise TriggerConfigError(
                        f"Cron expression fires more often than every {settings.scheduler_min_interval_seconds}s"
                    )
    except ScheduleError as exc:
        raise TriggerConfigError(str(exc)) from exc

    if "enabled" in out and not isinstance(out["enabled"], bool):
        raise TriggerConfigError("enabled must be a boolean")
    input_data = out.get("inputData", {})
    if not isinstance(input_data, dict):
        raise TriggerConfigError("inputData must be an object")
    if len(json.dumps(input_data).encode()) > MAX_STATIC_INPUT_BYTES:
        raise TriggerConfigError("inputData is too large")
    return out


def validate_webhook_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise TriggerConfigError("Webhook config must be an object")
    out = dict(config)
    methods = out.get("allowedMethods") or ["POST"]
    if (
        not isinstance(methods, list)
        or not methods
        or any(not isinstance(m, str) or m.upper() not in WEBHOOK_METHODS for m in methods)
    ):
        raise TriggerConfigError(f"allowedMethods must be a non-empty subset of {list(WEBHOOK_METHODS)}")
    out["allowedMethods"] = sorted({m.upper() for m in methods})

    auth_mode = out.get("authMode") or "signature"
    if auth_mode not in WEBHOOK_AUTH_MODES:
        raise TriggerConfigError(f"authMode must be one of {list(WEBHOOK_AUTH_MODES)}")
    out["authMode"] = auth_mode

    schema = out.get("payloadSchema")
    if schema is not None:
        if not isinstance(schema, dict):
            raise TriggerConfigError("payloadSchema must be a JSON Schema object")
        if len(json.dumps(schema).encode()) > MAX_PAYLOAD_SCHEMA_BYTES:
            raise TriggerConfigError("payloadSchema is too large")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise TriggerConfigError(f"payloadSchema is not a valid JSON Schema: {exc.message}") from exc

    rate = out.get("rateLimitPerMinute")
    if rate is not None and (not isinstance(rate, int) or isinstance(rate, bool) or not 1 <= rate <= 6000):
        raise TriggerConfigError("rateLimitPerMinute must be an integer between 1 and 6000")
    if "enabled" in out and not isinstance(out["enabled"], bool):
        raise TriggerConfigError("enabled must be a boolean")
    return out


def validate_event_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise TriggerConfigError("Event config must be an object")
    out = dict(config)
    event_type = out.get("eventType")
    definition = get_event_definition(event_type) if isinstance(event_type, str) else None
    if definition is None:
        raise TriggerConfigError(f"Unknown eventType '{event_type}'")
    filters = out.get("filters") or {}
    if not isinstance(filters, dict):
        raise TriggerConfigError("filters must be an object")
    for key, value in filters.items():
        if key not in definition.filterable_fields:
            raise TriggerConfigError(
                f"Cannot filter '{event_type}' by '{key}'; allowed: {sorted(definition.filterable_fields)}"
            )
        if not isinstance(value, (str, int, bool)):
            raise TriggerConfigError(f"Filter '{key}' must be a string, number or boolean")
    out["filters"] = filters
    return out


def validate_config(trigger_type: str, config: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    if trigger_type == "schedule":
        return validate_schedule_config(config, **kwargs)
    if trigger_type == "webhook":
        return validate_webhook_config(config)
    if trigger_type == "event":
        return validate_event_config(config)
    raise TriggerConfigError(f"Unknown trigger type '{trigger_type}'")
