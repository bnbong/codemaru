import pytest

from codemaru.web.query import QueryError, QueryRejection, parse_request, validate_request


def _parse(**kw):
    base = {"github": "octocat", "boj": None, "leetcode": None, "theme": None, "compact": None}
    base.update(kw)
    return parse_request(**base)


def test_animate_defaults_on_when_absent():
    _profile, options = _parse(animate=None)
    assert options.animate is True


def test_animate_can_be_disabled():
    _profile, options = _parse(animate="false")
    assert options.animate is False


def test_animate_accepts_truthy_values():
    for value in ("true", "1", "yes", "on"):
        _profile, options = _parse(animate=value)
        assert options.animate is True


def test_animate_rejects_garbage():
    with pytest.raises(QueryError):
        _parse(animate="maybe")


def test_compact_still_defaults_false():
    _profile, options = _parse(compact=None)
    assert options.compact is False


def test_jungol_is_parsed_onto_the_profile():
    profile, _options = _parse(jungol="demo_handle")
    assert profile.jungol == "demo_handle"


def test_jungol_absent_stays_none():
    profile, _options = _parse()
    assert profile.jungol is None


def test_blank_jungol_becomes_none():
    profile, _options = _parse(jungol="   ")
    assert profile.jungol is None


def test_invalid_jungol_raises_a_named_query_error():
    with pytest.raises(QueryError, match="jungol"):
        _parse(jungol="bad handle")


# --- validate_request: the non-raising entry point the HTTP routes use ---
#
# The routes must not build a response from a caught exception (CodeQL
# py/stack-trace-exposure), so they call validate_request, which hands back a
# QueryRejection value instead of raising. These pin the exact user-facing text
# so the switch away from exceptions cannot quietly degrade the messages.

_GITHUB_INVALID = "github: invalid GitHub username (letters, numbers and single hyphens only)"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"github": None}, "github: a GitHub username is required"),
        ({"github": "   "}, "github: a GitHub username is required"),
        ({"github": "-bad"}, _GITHUB_INVALID),
        ({"github": "foo_bar"}, _GITHUB_INVALID),
        ({"github": "x" * 40}, _GITHUB_INVALID),
        ({"boj": "bad handle"}, "boj: invalid handle (letters, numbers, . _ - only)"),
        ({"leetcode": "x" * 40}, "leetcode: invalid handle (letters, numbers, . _ - only)"),
        ({"jungol": "bad handle"}, "jungol: invalid handle (letters, numbers, . _ - only)"),
        ({"theme": "neon"}, "theme: must be one of default, dark, transparent"),
        ({"compact": "ture"}, "compact: must be true or false"),
        ({"animate": "maybe"}, "animate: must be true or false"),
        # The first problem wins, in field order: github, judges, theme, flags.
        ({"github": "bad_", "boj": "bad handle"}, _GITHUB_INVALID),
        (
            {"boj": "a b", "jungol": "c d"},
            "boj: invalid handle (letters, numbers, . _ - only)",
        ),
        (
            {"theme": "neon", "compact": "maybe"},
            "theme: must be one of default, dark, transparent",
        ),
    ],
)
def test_validate_request_rejects_with_the_exact_message(params, message):
    kw = {"github": "octocat", **params}
    result = validate_request(kw.pop("github"), **kw)
    assert isinstance(result, QueryRejection)
    assert result.message == message


def test_validate_request_returns_profile_and_options_for_valid_input():
    result = validate_request(
        " octocat ", boj=" baek ", leetcode="", jungol="jo", theme="Dark", compact="1"
    )
    assert not isinstance(result, QueryRejection)
    profile, options = result
    assert profile.github == "octocat"
    assert profile.boj == "baek"
    assert profile.leetcode is None
    assert profile.jungol == "jo"
    assert options.theme.value == "dark"
    assert options.compact is True
    assert options.animate is True


def test_parse_request_raises_the_same_message_validate_request_returns():
    rejection = validate_request("octocat", jungol="bad handle")
    assert isinstance(rejection, QueryRejection)
    with pytest.raises(QueryError) as info:
        parse_request("octocat", jungol="bad handle")
    assert str(info.value) == rejection.message
