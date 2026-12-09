"""Email over SMTP (a configured provider connection). Real SMTP delivery:
nothing is simulated. Recipient restrictions and the external-recipient
approval policy are enforced server-side."""

from __future__ import annotations

import asyncio
import re
import smtplib
import socket
import ssl
import uuid
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Any

from app.core.config import get_settings
from app.tools.base import RISK_WRITE, ToolContext, ToolError, ToolSpec
from app.tools.net import default_resolver, ip_is_blocked, private_networks_allowed
from app.tools.providers._common import require_credential
from app.tools.registry import register_tool

_ADDR = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.[A-Za-z]{2,}$")


def _clean_header(value: str, label: str) -> str:
    if any(c in value for c in ("\r", "\n", "\x00")):
        raise ToolError("invalid_argument", f"{label} contains illegal characters")
    return value.strip()


def _normalise(addresses: list[str], label: str) -> list[str]:
    out = []
    for raw in addresses:
        _clean_header(raw, label)
        name, addr = parseaddr(raw)
        if name or addr != raw.strip() or not _ADDR.fullmatch(addr):
            raise ToolError("invalid_argument", f"Invalid {label} address")
        out.append(addr.lower())
    return list(dict.fromkeys(out))


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[1].lower()


def _check_restrictions(settings: dict[str, Any], recipients: list[str]) -> None:
    domains = [d.lower().lstrip("@") for d in settings.get("allowedRecipientDomains") or []]
    exact = [a.lower() for a in settings.get("allowedRecipients") or []]
    if not domains and not exact:
        return
    for r in recipients:
        if r not in exact and _domain(r) not in domains:
            raise ToolError("recipient_not_allowed", "A recipient is not permitted for this agent")


def approval_policy(args: dict[str, Any], settings: dict[str, Any]) -> str | None:
    try:
        recipients = _normalise(list(args.get("to", [])) + list(args.get("cc", []) or []), "recipient")
    except ToolError:
        return None  # invalid args fail validation before this matters
    internal = {d.lower().lstrip("@") for d in settings.get("internalDomains") or []}
    external = [r for r in recipients if _domain(r) not in internal]
    if external:
        return f"Email to {len(external)} external recipient(s)"
    return None


# Connect to the pre-validated IP but keep the real hostname for TLS checks.
class _SMTP(smtplib.SMTP):
    pinned_ip: str = ""

    def _get_socket(self, host, port, timeout):
        return socket.create_connection((self.pinned_ip, port), timeout)


class _SMTPSSL(smtplib.SMTP_SSL):
    pinned_ip: str = ""

    def _get_socket(self, host, port, timeout):
        raw = socket.create_connection((self.pinned_ip, port), timeout)
        return self.context.wrap_socket(raw, server_hostname=self._host)


def _pinned(cls, ip: str):
    # Per-call subclass: concurrent sends never share a pinned address.
    return type("Pinned" + cls.__name__, (cls,), {"pinned_ip": ip})


async def _resolve_smtp(host: str, port: int) -> str:
    ips = await default_resolver(host, port)
    if not private_networks_allowed() and any(ip_is_blocked(i) for i in ips):
        raise ToolError("blocked_address", "SMTP host resolves to a private or internal address")
    return ips[0]


def _send_blocking(creds: dict, config: dict, ip: str, msg: EmailMessage, timeout: float) -> None:
    host, port = creds["host"], int(creds.get("port") or 587)
    mode = creds.get("security", "starttls")
    ctx = ssl.create_default_context()
    try:
        client: smtplib.SMTP
        if mode == "ssl":
            client = _pinned(_SMTPSSL, ip)(host, port, timeout=timeout, context=ctx)
        else:
            client = _pinned(_SMTP, ip)(host, port, timeout=timeout)
            if mode == "starttls":
                client.starttls(context=ctx)
        with client:
            if creds.get("username"):
                client.login(creds["username"], creds["password"])
            refused = client.send_message(msg)
        if refused:
            raise ToolError("recipient_refused", "The SMTP server refused one or more recipients")
    except ToolError:
        raise
    except smtplib.SMTPAuthenticationError as exc:
        raise ToolError("auth_failed", "SMTP authentication failed") from exc
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        raise ToolError("smtp_error", f"SMTP delivery failed ({type(exc).__name__}: {exc})", retryable=False) from exc


async def handler(args: dict[str, Any], ctx: ToolContext) -> Any:
    creds = require_credential(ctx, "host", "password") if (ctx.credentials or {}).get("username") else require_credential(ctx, "host")
    from_addr = ctx.connection_config.get("fromAddress")
    if not from_addr or not _ADDR.fullmatch(from_addr):
        raise ToolError("not_configured", "The email connection has no valid fromAddress")
    to = _normalise(args["to"], "recipient")
    cc = _normalise(args.get("cc") or [], "cc")
    recipients = list(dict.fromkeys(to + cc))
    if len(recipients) > 20:
        raise ToolError("invalid_argument", "Too many recipients (max 20)")
    _check_restrictions(ctx.settings, recipients)
    subject = _clean_header(args["subject"], "subject")
    if not subject:
        raise ToolError("invalid_argument", "subject must not be empty")
    body = args["body"]
    if not body.strip():
        raise ToolError("invalid_argument", "body must not be empty")

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=_domain(from_addr))
    msg.set_content(body)

    host, port = creds["host"], int(creds.get("port") or 587)
    ip = await _resolve_smtp(host, port)
    await asyncio.wait_for(
        asyncio.to_thread(_send_blocking, creds, ctx.connection_config, ip, msg, ctx.timeout_seconds),
        timeout=ctx.timeout_seconds + 5,
    )
    return {"accepted": recipients, "messageId": msg["Message-ID"]}


def _validate_settings(settings: dict[str, Any]) -> None:
    for key in ("allowedRecipientDomains", "allowedRecipients", "internalDomains"):
        v = settings.get(key)
        if v is not None and not (isinstance(v, list) and all(isinstance(i, str) for i in v)):
            raise ValueError(f"{key} must be a list of strings")


register_tool(ToolSpec(
    key="email.send", name="Send email", category="email", version="1.0.0", provider="smtp",
    description="Send a plain-text email through the configured SMTP connection.",
    input_schema={"type": "object", "additionalProperties": False, "required": ["to", "subject", "body"], "properties": {
        "to": {"type": "array", "items": {"type": "string", "maxLength": 320}, "minItems": 1, "maxItems": 20},
        "cc": {"type": "array", "items": {"type": "string", "maxLength": 320}, "maxItems": 20},
        "subject": {"type": "string", "minLength": 1, "maxLength": 255},
        "body": {"type": "string", "minLength": 1, "maxLength": 50000}}},
    risk=RISK_WRITE, approval_policy=approval_policy, validate_settings=_validate_settings,
    settings_schema={"type": "object", "properties": {
        "allowedRecipientDomains": {"type": "array", "items": {"type": "string"}},
        "allowedRecipients": {"type": "array", "items": {"type": "string"}},
        "internalDomains": {"type": "array", "items": {"type": "string"}}}},
    timeout_seconds=30, handler=handler,
    docs="Delivery uses real SMTP. Under the 'policy' approval mode, mail to any recipient outside internalDomains "
    "requires human approval. Never retried automatically (not idempotent).",
))


def _probe_blocking(creds: dict, ip: str, timeout: float) -> None:
    ctx = ssl.create_default_context()
    host, port, mode = creds["host"], int(creds.get("port") or 587), creds.get("security", "starttls")
    try:
        if mode == "ssl":
            client: smtplib.SMTP = _pinned(_SMTPSSL, ip)(host, port, timeout=timeout, context=ctx)
        else:
            client = _pinned(_SMTP, ip)(host, port, timeout=timeout)
            if mode == "starttls":
                client.starttls(context=ctx)
        with client:
            if creds.get("username"):
                client.login(creds["username"], creds["password"])
            client.noop()
    except smtplib.SMTPAuthenticationError as exc:
        raise ToolError("auth_failed", "SMTP authentication failed") from exc
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        raise ToolError("smtp_error", f"SMTP connection failed ({type(exc).__name__})") from exc


async def smtp_probe(creds: dict) -> None:
    ip = await _resolve_smtp(creds["host"], int(creds.get("port") or 587))
    await asyncio.to_thread(_probe_blocking, creds, ip, get_settings().smtp_default_timeout_seconds)
