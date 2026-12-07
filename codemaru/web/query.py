"""Parse and validate card/summary query parameters into domain models.

Routes never touch raw query values directly — they call ``validate_request``
and render the single, friendly message of the ``QueryRejection`` it returns.

Why a returned value and not an exception: a response built from a caught
exception's text is what CodeQL's ``py/stack-trace-exposure`` flags, even when
the text is ours. Every rejection message is assembled here from fixed reasons
and trusted field names, so nothing an HTTP response shows comes out of an
exception object. ``parse_request`` keeps the raising form for the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import ValidationError

from codemaru.adapters.registry import JUDGES
from codemaru.models.input import (
    GITHUB_INVALID_REASON,
    GITHUB_RE,
    HANDLE_INVALID_REASON,
    PLATFORM_RE,
    ProfileInput,
)
from codemaru.models.render import RenderOptions, ThemeName

_TRUTHY = {"true", "1", "yes", "on"}
_FALSY = {"false", "0", "no", "off", ""}

# Fixed user-facing reasons, keyed by the check that failed. Field names are
# prefixed at the call site, always from a constant (never from input).
_GITHUB_REQUIRED = "a GitHub username is required"
_THEME_INVALID = "must be one of default, dark, transparent"
_BOOL_INVALID = "must be true or false"
# Only reachable if ProfileInput gains a rule the pre-validation below misses.
_PROFILE_INVALID = "invalid value"


class QueryError(ValueError):
    """Raised by ``parse_request`` when validation fails; message is user-facing."""


@dataclass(frozen=True)
class QueryRejection:
    """Why a request was rejected: ``"<field>: <reason>"``, safe to show users."""

    field: str
    reason: str

    @property
    def message(self) -> str:
        return f"{self.field}: {self.reason}"


def validate_request(
    github: str | None,
    boj: str | None = None,
    leetcode: str | None = None,
    jungol: str | None = None,
    theme: str | None = None,
    compact: str | None = None,
    animate: str | None = None,
) -> tuple[ProfileInput, RenderOptions] | QueryRejection:
    """Return (profile, options), or a QueryRejection naming the first problem.

    Problems are reported in field order: github, the judges (registry order,
    which matches ProfileInput's field order), theme, compact, animate.
    """
    if not github or not github.strip():
        return QueryRejection("github", _GITHUB_REQUIRED)
    if not GITHUB_RE.match(github.strip()):
        return QueryRejection("github", GITHUB_INVALID_REASON)

    # The judge params stay explicit in the signature (they mirror the public
    # query contract, which FastAPI also declares by name), but the profile is
    # assembled by walking the registry so a new judge flows through unchanged.
    # A new judge is appended in registry order, which shifts the positions after
    # it — so callers pass everything but ``github`` by keyword.
    supplied = {"boj": boj, "leetcode": leetcode, "jungol": jungol}
    handles: dict[str, str | None] = {}
    for judge in JUDGES:
        # Same normalization as ProfileInput: strip, and blank means absent.
        handle = (supplied.get(judge.param) or "").strip() or None
        if handle is not None and not PLATFORM_RE.match(handle):
            return QueryRejection(judge.param, HANDLE_INVALID_REASON)
        handles[judge.param] = handle

    try:
        profile = ProfileInput(github=github, **handles)
    except ValidationError:
        # The checks above mirror every ProfileInput rule, so this is a drift
        # guard; the generic reason keeps the exception's text out of responses.
        return QueryRejection("query", _PROFILE_INVALID)

    theme_value = (theme or "default").strip().lower()
    if theme_value not in {t.value for t in ThemeName}:
        return QueryRejection("theme", _THEME_INVALID)
    theme_enum = ThemeName(theme_value)

    is_compact = _parse_bool(compact, default=False)
    if is_compact is None:
        return QueryRejection("compact", _BOOL_INVALID)
    # Animation is on by default; an absent param keeps it on.
    is_animate = _parse_bool(animate, default=True)
    if is_animate is None:
        return QueryRejection("animate", _BOOL_INVALID)
    return profile, RenderOptions(theme=theme_enum, compact=is_compact, animate=is_animate)


def parse_request(
    github: str | None,
    boj: str | None = None,
    leetcode: str | None = None,
    jungol: str | None = None,
    theme: str | None = None,
    compact: str | None = None,
    animate: str | None = None,
) -> tuple[ProfileInput, RenderOptions]:
    """Return (profile, options) or raise QueryError with a friendly message.

    The raising form of ``validate_request``, for non-HTTP callers (the CLI).
    HTTP routes use ``validate_request`` directly.
    """
    result = validate_request(
        github,
        boj=boj,
        leetcode=leetcode,
        jungol=jungol,
        theme=theme,
        compact=compact,
        animate=animate,
    )
    if isinstance(result, QueryRejection):
        raise QueryError(result.message)
    return result


def _parse_bool(value: str | None, *, default: bool) -> bool | None:
    """Parse a boolean flag; ``None`` means the value is not a recognized spelling."""
    normalized = (value or "").strip().lower()
    if value is None or normalized == "":
        return default
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    return None
