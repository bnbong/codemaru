import logging
from datetime import UTC, datetime
from typing import Any

import pytest

from codemaru.adapters import solvedac
from codemaru.adapters.solvedac import (
    fetch_solvedac,
    parse_difficulty,
    parse_solvedac,
    profile_url,
)
from codemaru.models.snapshot import DifficultyDistribution, PlatformStatus
from tests.adapters.fakes import FakeResponse, RecordedCall, async_session_factory

_TS = datetime(2026, 5, 31, tzinfo=UTC)

_CLIENT_ID = "cid-1234"
_CLIENT_SECRET = "csecret-do-not-leak-5678"
_CREDS = {"client_id": _CLIENT_ID, "client_secret": _CLIENT_SECRET}


def _profile(**overrides: Any) -> dict[str, Any]:
    """A ``GET /api/v4/users/{handle}`` 200 body, shaped by the official OpenAPI
    schema (every field the schema marks required is present)."""
    body: dict[str, Any] = {
        "id": 1234,
        "handle": "demo",
        "tier": 18,
        "profileImageUrl": None,
        "bio": None,
        "rating": 1640,
        "solvedCount": 1420,
        "voteCount": 3,
        "reputation": 0,
        "maxStreak": 40,
        "currentStreak": 2,
        "streakVacation": None,
        "streakCountedToday": False,
        "streakFrozenYesterday": False,
        "noRatingSolvedCount": 12,
        "streakTheme": None,
        "background": None,
        "isRival": False,
        "isReverseRival": False,
        "ojAccounts": [],
        "linkedAccounts": [],
        "affiliations": [],
        "class": 6,
        "classPlus": False,
        "classStar": False,
        "classStars": False,
        "badge": None,
        "ratingByProblemsSum": 1500,
        "ratingByClass": 100,
        "ratingBySolvedCount": 40,
        "ratingProblemsCutoff": 15,
        "ratingProblemsHistogram": [0] * 31,
        "bans": [],
        "tagRatings": [],
        "metadata": {
            "countryCode": None,
            "pronouns": None,
            "name": None,
            "nameNative": None,
            "birthday": None,
        },
    }
    body.update(overrides)
    return body


def _error(code: str, message: str = "") -> dict[str, Any]:
    """The v4 error envelope: ``{"error": {"code", "message"}}``."""
    return {"error": {"code": code, "message": message}}


_URL = profile_url("demo")

_STATS = [
    {"level": 3, "solved": 100},  # bronze
    {"level": 8, "solved": 200},  # silver
    {"level": 18, "solved": 50},  # platinum
    {"level": 0, "solved": 999},  # unrated, ignored
]


# --- parsing ---------------------------------------------------------------


def test_profile_url_targets_v4_users_path():
    assert profile_url("demo") == "https://solved.ac/api/v4/users/demo"


def test_profile_url_escapes_the_handle():
    # The handle becomes a path segment, so it must not be able to add segments.
    assert profile_url("a/b?c") == "https://solved.ac/api/v4/users/a%2Fb%3Fc"


def test_parse_difficulty_buckets_by_band():
    dist = parse_difficulty(_STATS)
    assert dist.bronze == 100
    assert dist.silver == 200
    assert dist.platinum == 50
    assert dist.gold == 0


def test_parse_solvedac_maps_v4_profile_fields():
    snap = parse_solvedac(_profile(), None, "demo", _TS)
    assert snap.handle == "demo"
    assert snap.tier == 18
    assert snap.rating == 1640
    assert snap.solved_count == 1420
    assert snap.class_level == 6


def test_parse_solvedac_without_distribution_is_ok_but_flags_it_unknown():
    # v4 never publishes the distribution, so its absence is a property of the
    # source rather than a degraded read: ok, no note, and an explicit flag so
    # scoring treats the zero-filled bands as unknown rather than as zero.
    snap = parse_solvedac(_profile(), None, "demo", _TS)
    assert snap.status is PlatformStatus.OK
    assert snap.note is None
    assert snap.difficulty_available is False
    assert snap.difficulty == DifficultyDistribution()
    assert snap.judge_view().hard_volume is None


def test_parse_solvedac_zero_solves_without_distribution_is_known_empty():
    snap = parse_solvedac(_profile(solvedCount=0), None, "demo", _TS)
    assert snap.status is PlatformStatus.OK
    assert snap.difficulty_available is True
    assert snap.judge_view().hard_volume == 0.0


def test_parse_solvedac_with_distribution_is_ok():
    snap = parse_solvedac(_profile(), _STATS, "demo", _TS)
    assert snap.status is PlatformStatus.OK
    assert snap.note is None
    assert snap.difficulty_available is True
    assert snap.difficulty.silver == 200


def test_parse_solvedac_null_tier_is_unrated():
    # v4 types ``tier`` as integer | null.
    snap = parse_solvedac(_profile(tier=None), None, "demo", _TS)
    assert snap.tier == 0


def test_parse_solvedac_clamps_tier_31_to_the_30_scale():
    # v4 allows tier up to 31 (one step above Ruby I); the card scale stops at 30.
    snap = parse_solvedac(_profile(tier=31), None, "demo", _TS)
    assert snap.tier == 30


def test_parse_solvedac_clamps_out_of_range_tier():
    assert parse_solvedac(_profile(tier=99), None, "demo", _TS).tier == 30
    assert parse_solvedac(_profile(tier=-3), None, "demo", _TS).tier == 0


def test_parse_solvedac_tolerates_null_counters():
    snap = parse_solvedac(
        _profile(rating=None, solvedCount=None, **{"class": None}), None, "demo", _TS
    )
    assert snap.rating == 0
    assert snap.solved_count == 0
    assert snap.class_level == 0


# --- fetching --------------------------------------------------------------


async def test_fetch_solvedac_without_credentials_makes_no_request(
    monkeypatch: pytest.MonkeyPatch,
):
    calls: list[RecordedCall] = []
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory({}, calls))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5)

    assert calls == []
    assert snap.status is PlatformStatus.UNAVAILABLE
    assert snap.note == "not configured"
    assert snap.handle == "demo"


@pytest.mark.parametrize(
    ("client_id", "client_secret"),
    [(None, None), ("", ""), (_CLIENT_ID, None), (None, _CLIENT_SECRET), ("  ", _CLIENT_SECRET)],
)
async def test_fetch_solvedac_needs_both_credentials(
    monkeypatch: pytest.MonkeyPatch, client_id: str | None, client_secret: str | None
):
    calls: list[RecordedCall] = []
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory({}, calls))

    snap = await fetch_solvedac(
        "demo", fetched_at=_TS, timeout=5, client_id=client_id, client_secret=client_secret
    )

    assert calls == []
    assert snap.note == "not configured"


async def test_fetch_solvedac_sends_client_credentials(monkeypatch: pytest.MonkeyPatch):
    calls: list[RecordedCall] = []
    routes = {_URL: FakeResponse(200, _profile())}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes, calls))

    await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)

    (call,) = calls
    assert call.url == _URL
    assert call.headers is not None
    assert call.headers["x-client-id"] == _CLIENT_ID
    assert call.headers["x-client-secret"] == _CLIENT_SECRET


async def test_fetch_solvedac_profile_is_ok_without_distribution(
    monkeypatch: pytest.MonkeyPatch,
):
    # v4 has no public endpoint for the full solved-by-level distribution, so a
    # good profile comes back ok with the distribution zeroed and flagged unknown.
    routes = {_URL: FakeResponse(200, _profile())}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)

    assert snap.status is PlatformStatus.OK
    assert snap.note is None
    assert snap.tier == 18
    assert snap.solved_count == 1420
    assert snap.rating == 1640
    assert snap.class_level == 6
    assert snap.difficulty == DifficultyDistribution()
    assert snap.difficulty_available is False


async def test_fetch_solvedac_keeps_the_canonical_handle(monkeypatch: pytest.MonkeyPatch):
    routes = {profile_url("DEMO"): FakeResponse(200, _profile(handle="demo"))}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("DEMO", fetched_at=_TS, timeout=5, **_CREDS)
    assert snap.handle == "demo"


async def test_fetch_solvedac_unexpected_payload_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
):
    # A 200 that doesn't look like a profile (no "tier" key) is schema drift,
    # not a real profile — must degrade rather than being parsed as-is.
    routes = {_URL: FakeResponse(200, {"handle": "demo"})}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)
    assert snap.status is PlatformStatus.UNAVAILABLE
    assert snap.note == "unexpected response"


async def test_fetch_solvedac_non_object_payload_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
):
    routes = {_URL: FakeResponse(200, [1, 2, 3])}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)
    assert snap.note == "unexpected response"


@pytest.mark.parametrize(
    ("status", "body", "note"),
    [
        (404, _error("NOT_FOUND", "User not found."), "user not found"),
        (401, _error("MISSING_CLIENT_CREDENTIALS"), "client credentials rejected"),
        (403, _error("FORBIDDEN"), "access forbidden"),
        (429, _error("RATE_LIMITED"), "rate limited"),
        (410, {"error": "GONE"}, "http 410"),
        (500, {}, "http 500"),
    ],
)
async def test_fetch_solvedac_http_errors_get_distinct_notes(
    monkeypatch: pytest.MonkeyPatch, status: int, body: Any, note: str
):
    routes = {_URL: FakeResponse(status, body)}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)
    assert snap.status is PlatformStatus.UNAVAILABLE
    assert snap.note == note


async def test_fetch_solvedac_network_error_is_unavailable(monkeypatch: pytest.MonkeyPatch):
    routes = {_URL: RuntimeError("cloudflare 403")}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)
    assert snap.status is PlatformStatus.UNAVAILABLE
    assert snap.note == "request failed"


async def test_fetch_solvedac_never_leaks_the_secret(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    # Even an exception whose message echoes the secret (as some HTTP stacks do
    # with request headers) must not surface it in the note or the log line.
    routes: dict[str, Any] = {_URL: RuntimeError(f"boom x-client-secret: {_CLIENT_SECRET}")}
    monkeypatch.setattr(solvedac, "AsyncSession", async_session_factory(routes))
    caplog.set_level(logging.DEBUG)

    snap = await fetch_solvedac("demo", fetched_at=_TS, timeout=5, **_CREDS)

    assert _CLIENT_SECRET not in (snap.note or "")
    assert _CLIENT_SECRET not in snap.model_dump_json()
    assert _CLIENT_SECRET not in caplog.text
