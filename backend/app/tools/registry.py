"""Central tool registry: registration, discovery, validation."""

from __future__ import annotations

import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from app.tools.base import ToolSpec

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_REGISTRY: dict[str, ToolSpec] = {}


class ToolRegistrationError(Exception):
    pass


def register_tool(spec: ToolSpec, *, replace: bool = False) -> ToolSpec:
    if not _KEY_RE.fullmatch(spec.key):
        raise ToolRegistrationError(f"Invalid tool key '{spec.key}' (expected e.g. 'github.list_repos')")
    if spec.key in _REGISTRY and not replace:
        raise ToolRegistrationError(f"Tool '{spec.key}' is already registered")
    try:
        Draft202012Validator.check_schema(spec.input_schema)
        if spec.output_schema:
            Draft202012Validator.check_schema(spec.output_schema)
    except SchemaError as exc:
        raise ToolRegistrationError(f"Tool '{spec.key}' has an invalid schema: {exc.message}") from exc
    if spec.input_schema.get("type") != "object":
        raise ToolRegistrationError(f"Tool '{spec.key}' input schema must be an object schema")
    _REGISTRY[spec.key] = spec
    return spec


def unregister_tool(key: str) -> None:
    _REGISTRY.pop(key, None)


def get_tool(key: str) -> ToolSpec | None:
    _ensure_loaded()
    return _REGISTRY.get(key)


def list_tools(*, category: str | None = None, provider: str | None = None) -> list[ToolSpec]:
    _ensure_loaded()
    tools = sorted(_REGISTRY.values(), key=lambda t: (t.category, t.key))
    if category:
        tools = [t for t in tools if t.category == category]
    if provider:
        tools = [t for t in tools if t.provider == provider]
    return tools


_LOADED = False


def _ensure_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    from app.tools import providers  # noqa: F401  (registers built-ins on import)


def validate_args(spec: ToolSpec, args: Any) -> list[str]:
    """Returns human-readable validation errors (empty = valid). Values are
    never echoed back, only paths and constraint messages."""
    if not isinstance(args, dict):
        return ["arguments must be a JSON object"]
    validator = Draft202012Validator(spec.input_schema)
    errors = []
    for err in sorted(validator.iter_errors(args), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path) or "(root)"
        errors.append(f"{path}: {_describe(err)}"[:300])
    return errors[:10]


def _describe(err) -> str:
    """Message built from the schema only: the offending *value* is never
    echoed (it may be a secret or huge)."""
    v = err.validator
    if v == "required":
        missing = [k for k in err.validator_value if isinstance(err.instance, dict) and k not in err.instance]
        return "missing required " + ", ".join(f"'{k}'" for k in missing[:5])
    if v == "additionalProperties" and isinstance(err.instance, dict):
        props = (err.schema or {}).get("properties", {})
        extra = [str(k)[:40] for k in err.instance if k not in props]
        return "unexpected propert" + ("ies " if len(extra) > 1 else "y ") + ", ".join(f"'{k}'" for k in extra[:5])
    if isinstance(err.validator_value, (int, float, str, bool)) and not isinstance(err.validator_value, bool) and v != "pattern":
        return f"violates {v} constraint ({err.validator_value})"
    return f"failed '{v}' check"


def validate_output(spec: ToolSpec, data: Any) -> str | None:
    if not spec.output_schema:
        return None
    errs = list(Draft202012Validator(spec.output_schema).iter_errors(data))
    if errs:
        return "; ".join(_describe(e) for e in errs[:3])
    return None


def public_description(spec: ToolSpec, args_example: Any = None) -> dict[str, Any]:
    return {
        "key": spec.key,
        "name": spec.name,
        "description": spec.description,
        "category": spec.category,
        "version": spec.version,
        "provider": spec.provider,
        "risk": spec.risk,
        "inputSchema": spec.input_schema,
        "outputSchema": spec.output_schema,
        "settingsSchema": spec.settings_schema,
        "requiredPermissions": list(spec.required_permissions),
        "timeoutSeconds": spec.timeout_seconds,
        "retry": {"maxAttempts": spec.retry.max_attempts, "backoffSeconds": spec.retry.backoff_seconds},
        "availability": spec.availability(),
        "docs": spec.docs,
    }
