"""solved.ac adapter (public API v4).

Uses the solved.ac v4 API (no BOJ scraping). v3 was retired and answers every
call with ``410 GONE``. v4 requires a registered app's credentials on every
request (``x-client-id`` / ``x-client-secret`` headers, issued at
backstage.solved.ac); without them the adapter makes no request and returns
``unavailable`` ("not configured").

- ``GET /api/v4/users/{handle}`` for tier, rating, solved count, and class

v4 has no public endpoint for the *full* solved-by-difficulty distribution that
v3's ``user/problem_stats`` gave: the profile's ``ratingProblemsHistogram`` only
covers the problems that count toward rating, and ``users/{handle}/tags/{key}/
histogram`` is per-tag (tags overlap and untagged problems are missing). So the
profile metrics are returned with the distribution zeroed and
``difficulty_available=False``. That absence is a permanent property of the API,
not a degraded read, so the snapshot stays ``ok`` (and is cached normally);
scoring treats the zeroed bands as unknown and leans on the tier instead.

solved.ac sits behind Cloudflare, which rejects plain-Python TLS fingerprints
(``httpx``/``curl`` get a 403 "Just a moment…" challenge regardless of headers or
IP). So this adapter uses ``curl_cffi`` with Chrome impersonation — a real
browser TLS/JA3 fingerprint — to read the API.

The client secret is a credential: it is only ever placed in the request
headers, never in a note, a log line, or an exception message.
"""

from __future__ import annotations

from datetime import datetime
from time import monotonic
from typing import Any
from urllib.parse import quote

from curl_cffi.requests import AsyncSession

# The difficulty-band table moved to adapters/tiers.py so judges sharing the
# solved.ac tier scale can reuse it. Re-exported here so existing imports of
# ``solvedac.parse_difficulty`` (and the private helpers) keep working.
from codemaru.adapters.tiers import _BANDS, _band_for, parse_difficulty
from codemaru.models.snapshot import (
    PlatformStatus,
    SolvedAcSnapshot,
)
from codemaru.telemetry import log_adapter

API_BASE = "https://solved.ac/api/v4"

NOT_CONFIGURED_NOTE = "not configured"
NOT_FOUND_NOTE = "user not found"

# Statuses that mean something specific enough to name on the card/log, rather
# than the generic "http <code>". 401 is v4's answer to missing or wrong client
# credentials; 429 is the per-client token bucket running dry.
_STATUS_NOTES: dict[int, str] = {
    401: "client credentials rejected",
    403: "access forbidden",
    404: NOT_FOUND_NOTE,
    429: "rate limited",
}

# v4's schema allows tiers 0..31 (0 = Unrated, 1..30 = Bronze V .. Ruby I). The
# spec doesn't describe 31; solved.ac has historically used it for "Master", the
# step above Ruby I. The card's tier scale stops at Ruby I, so 31 clamps to 30.
_MAX_TIER = 30

__all__ = [
    "API_BASE",
    "NOT_CONFIGURED_NOTE",
    "NOT_FOUND_NOTE",
    "_BANDS",
    "_band_for",
    "fetch_solvedac",
    "parse_difficulty",
    "parse_solvedac",
    "profile_url",
    "unavailable_snapshot",
]


def profile_url(handle: str) -> str:
    """The v4 public-profile URL for ``handle``.

    The handle is a path segment, so it is fully percent-encoded: a ``/`` or
    ``?`` in it can't reach a different endpoint."""
    return f"{API_BASE}/users/{quote(handle, safe='')}"


def unavailable_snapshot(handle: str, note: str, fetched_at: datetime) -> SolvedAcSnapshot:
    """An all-zero snapshot standing in for data this platform could not supply.

    Public so the service layer can substitute one when the card-build budget
    cuts a fetch short, without duplicating the field list."""
    return SolvedAcSnapshot(
        status=PlatformStatus.UNAVAILABLE,
        fetched_at=fetched_at,
        note=note,
        handle=handle,
        tier=0,
        rating=0,
        solved_count=0,
        class_level=0,
    )


def _non_negative_int(value: Any) -> int:
    """Coerce a counter that may be null (or drift to a non-number) to ``>= 0``."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def parse_solvedac(
    profile: dict[str, Any],
    stats: list[dict[str, Any]] | None,
    handle: str,
    fetched_at: datetime,
) -> SolvedAcSnapshot:
    """Build a SolvedAcSnapshot from a v4 ``users/{handle}`` payload.

    ``stats`` is the optional solved-by-level distribution as ``{level, solved}``
    rows. ``None`` means the source does not publish it (always, today: v4 has
    no public endpoint for it). That is structural, not a failure, so the
    snapshot is still ``ok``: the distribution is zeroed and
    ``difficulty_available`` says the zeros are unknown, which scoring honours
    instead of reading them as "no hard solves". An account with no solves has
    nothing to distribute, so its (empty) distribution counts as known.
    """
    # v4 types tier as integer | null (null = no tier yet) over 0..31; clamp
    # onto the card's 0..30 scale.
    tier = min(_MAX_TIER, _non_negative_int(profile.get("tier")))
    solved_count = _non_negative_int(profile.get("solvedCount"))
    return SolvedAcSnapshot(
        status=PlatformStatus.OK,
        fetched_at=fetched_at,
        note=None,
        handle=profile.get("handle") or handle,
        tier=tier,
        rating=_non_negative_int(profile.get("rating")),
        solved_count=solved_count,
        class_level=_non_negative_int(profile.get("class")),
        difficulty=parse_difficulty(stats or []),
        difficulty_available=stats is not None or solved_count == 0,
    )


async def fetch_solvedac(
    handle: str,
    *,
    fetched_at: datetime,
    timeout: float,
    client_id: str | None = None,
    client_secret: str | None = None,
) -> SolvedAcSnapshot:
    """Fetch a solved.ac snapshot, mapping any failure to ``unavailable``.

    ``client_id`` / ``client_secret`` are the solved.ac app credentials v4
    requires; when either is missing no request is made.

    Uses its own curl_cffi session (browser-impersonating TLS) rather than the
    shared httpx client, since httpx is blocked by Cloudflare here.
    """
    # A thin wrapper around the real fetch so every exit path — ok, partial,
    # unavailable — is logged from one place.
    started = monotonic()
    snapshot = await _fetch_solvedac(
        handle,
        fetched_at=fetched_at,
        timeout=timeout,
        client_id=client_id,
        client_secret=client_secret,
    )
    log_adapter("solvedac", handle, status=snapshot.status, note=snapshot.note, started=started)
    return snapshot


async def _fetch_solvedac(
    handle: str,
    *,
    fetched_at: datetime,
    timeout: float,
    client_id: str | None,
    client_secret: str | None,
) -> SolvedAcSnapshot:
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    if not client_id or not client_secret:
        return unavailable_snapshot(handle, NOT_CONFIGURED_NOTE, fetched_at)

    headers = {"x-client-id": client_id, "x-client-secret": client_secret}
    try:
        # impersonate a real Chrome TLS/JA3 fingerprint to pass Cloudflare.
        async with AsyncSession(impersonate="chrome", timeout=timeout) as session:
            resp = await session.get(profile_url(handle), headers=headers)
            if resp.status_code != 200:
                note = _STATUS_NOTES.get(resp.status_code, f"http {resp.status_code}")
                return unavailable_snapshot(handle, note, fetched_at)
            profile = resp.json()
            if not isinstance(profile, dict) or "tier" not in profile:
                return unavailable_snapshot(handle, "unexpected response", fetched_at)
            return parse_solvedac(profile, None, handle, fetched_at)
    except Exception:  # noqa: BLE001 - degrade gracefully on any network/schema error
        # A fixed note, never the exception text: an HTTP stack's error message
        # can echo request headers, and those carry the client secret.
        return unavailable_snapshot(handle, "request failed", fetched_at)
