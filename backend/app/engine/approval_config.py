"""Pure validation of `human_approval` node configuration (camelCase keys
shared with the frontend builder)."""

from __future__ import annotations

import uuid
from typing import Any

ON_EXPIRE_VALUES = ("reject", "fail")
MAX_TIMEOUT_HOURS = 24 * 365
MAX_REQUIRED_APPROVALS = 10


def validate_approval_config(config: dict[str, Any]) -> list[str]:
    """Returns a list of error messages (empty when valid)."""
    errors: list[str] = []
    roles = config.get("approverRoles", [])
    if not isinstance(roles, list) or any(not isinstance(r, str) or not r.strip() for r in roles):
        errors.append("approverRoles must be a list of role names")
        roles = []
    users = config.get("assigneeUserIds", [])
    if not isinstance(users, list):
        errors.append("assigneeUserIds must be a list of user ids")
        users = []
    else:
        for u in users:
            try:
                uuid.UUID(str(u))
            except ValueError:
                errors.append(f"assigneeUserIds contains an invalid user id '{u}'")
                break
    required = config.get("requiredApprovals", 1)
    if (
        not isinstance(required, int)
        or isinstance(required, bool)
        or not 1 <= required <= MAX_REQUIRED_APPROVALS
    ):
        errors.append(f"requiredApprovals must be an integer between 1 and {MAX_REQUIRED_APPROVALS}")
    elif users and not roles and required > len(set(map(str, users))):
        errors.append("requiredApprovals exceeds the number of assigned approvers")
    timeout = config.get("timeoutHours")
    if timeout is not None and (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout <= MAX_TIMEOUT_HOURS
    ):
        errors.append(f"timeoutHours must be a positive number up to {MAX_TIMEOUT_HOURS}")
    if config.get("onExpire", "reject") not in ON_EXPIRE_VALUES:
        errors.append(f"onExpire must be one of {list(ON_EXPIRE_VALUES)}")
    if "allowSelfApproval" in config and not isinstance(config["allowSelfApproval"], bool):
        errors.append("allowSelfApproval must be a boolean")
    for key in ("title", "instructions"):
        if key in config and config[key] is not None and not isinstance(config[key], str):
            errors.append(f"{key} must be a string")
    fields = config.get("contextFields", [])
    if not isinstance(fields, list) or any(
        not isinstance(f, str) or not f.split(".")[0] in ("input", "node_outputs") for f in fields
    ):
        errors.append("contextFields must be a list of paths starting with 'input.' or 'node_outputs.'")
    return errors
