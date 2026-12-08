"""Minimal in-process rate limiting for brute-force-sensitive endpoints
(login, registration).

This is a simple, single-process sliding-window counter -- adequate for a
single-instance deployment ("where feasible", per the security
requirements) without introducing a distributed store. `app.core.config`
already provisions a `redis_url`; swapping this for a Redis-backed
limiter later is a drop-in replacement for `_hits` with no call-site
changes needed, since callers only interact with `enforce_rate_limit`.
"""

import time
from collections import defaultdict

from fastapi import HTTPException, Request, status

# key -> list of monotonic timestamps of recent hits within the window.
_hits: dict[str, list[float]] = defaultdict(list)


def _client_key(request: Request, scope: str, discriminator: str) -> str:
    client_ip = request.client.host if request.client else "unknown"
    return f"{scope}:{client_ip}:{discriminator}"


def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    discriminator: str,
    max_attempts: int,
    window_seconds: int,
) -> None:
    """Raises 429 if `discriminator` (e.g. an email address) has been hit
    more than `max_attempts` times from this client within the trailing
    `window_seconds`. Call this *before* doing the sensitive work (e.g.
    password verification) so failed attempts also count."""
    key = _client_key(request, scope, discriminator)
    now = time.monotonic()
    window_start = now - window_seconds

    recent = [t for t in _hits[key] if t >= window_start]
    if len(recent) >= max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please try again later.",
        )

    recent.append(now)
    _hits[key] = recent


def reset_rate_limits() -> None:
    """Test-only helper to avoid rate-limit state leaking between tests."""
    _hits.clear()
