"""A judge whose difficulty distribution is *structurally* unknown.

solved.ac v4 publishes no full solved-by-level distribution and JungOl's public
payload dropped its solved history, so for those snapshots the per-band counts
are not zero, they are unknown. These tests pin the contract that follows:

- the snapshot is ``ok`` (a permanent property of the source is not a degraded
  read), and exposes ``difficultyAvailable: false`` on the wire;
- the judge's hard volume is ``None`` (unknown), never ``0.0``;
- Depth with an unknown judge never drops below what the rating evidence alone
  gives, and no profile scores below the pre-0.7.0 averaging formula;
- confidence does not depend on the distribution at all.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from codemaru.core.confidence import compute_confidence
from codemaru.core.normalization import log_score, weighted_average
from codemaru.core.scoring import _algo_depth, compute_axis_scores
from codemaru.core.summary import build_summary
from codemaru.fixtures.demo import (
    full_bundle,
    github_fixture,
    jungol_fixture,
    leetcode_fixture,
    solvedac_fixture,
)
from codemaru.models.input import ProfileInput
from codemaru.models.snapshot import (
    DifficultyDistribution,
    JudgeView,
    JungOlSnapshot,
    LeetCodeSnapshot,
    LeetCodeSolved,
    PlatformStatus,
    SnapshotBundle,
    SolvedAcSnapshot,
)

_TS = datetime(2026, 12, 7, tzinfo=UTC)


def _boj_unknown(tier: int = 15, solved: int = 600) -> SolvedAcSnapshot:
    return SolvedAcSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        handle="baek",
        tier=tier,
        rating=1500,
        solved_count=solved,
        class_level=4,
        difficulty_available=False,
    )


def _jungol_unknown(tier: int = 14, solved: int = 300) -> JungOlSnapshot:
    return JungOlSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        handle="jo",
        account_id=1,
        tier=tier,
        rating=1400,
        rank=500,
        solved_count=solved,
        difficulty_available=False,
    )


def _leetcode(hard: int, rating: int | None = None) -> LeetCodeSnapshot:
    return LeetCodeSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        username="lc",
        solved=LeetCodeSolved(easy=30, medium=20, hard=hard),
        contest_rating=rating,
    )


def _legacy_algo_depth(judges: list[JudgeView]) -> float:
    """The 0.5.0 average, for views whose hard volume is fully known."""
    usable = [j for j in judges if j.usable]
    components: list[tuple[float, float]] = []
    ratings = [j.rating_evidence for j in usable if j.rating_evidence is not None]
    if ratings and max(ratings) > 0:
        components.append((max(ratings), 0.5))
    hard = sum(j.hard_volume or 0.0 for j in usable)
    if hard > 0:
        components.append((log_score(hard, 400), 0.5))
    return weighted_average(components)


# --- snapshot / view --------------------------------------------------------


def test_unknown_distribution_gives_an_unknown_hard_volume():
    assert _boj_unknown().judge_view().hard_volume is None
    assert _jungol_unknown().judge_view().hard_volume is None


def test_zero_solves_have_a_known_zero_hard_volume_even_without_a_distribution():
    # Nothing solved means there is nothing to distribute.
    assert _boj_unknown(tier=0, solved=0).judge_view().hard_volume == 0.0
    assert _jungol_unknown(tier=0, solved=0).judge_view().hard_volume == 0.0


def test_distribution_is_available_by_default():
    # Older cached payloads and every fixture carry no flag; they had a real
    # distribution, so the default must read as "known".
    assert solvedac_fixture().difficulty_available is True
    assert jungol_fixture().difficulty_available is True
    assert solvedac_fixture().judge_view().hard_volume is not None


def test_public_json_exposes_the_availability_flag():
    bundle = SnapshotBundle(github=github_fixture(), solvedac=_boj_unknown())
    summary = build_summary(ProfileInput(github="octocat", boj="baek"), bundle, _TS)
    payload = summary.model_dump(mode="json", by_alias=True)
    assert payload["snapshots"]["solvedac"]["difficultyAvailable"] is False
    # The distribution keeps its public shape, zero-filled.
    assert payload["snapshots"]["solvedac"]["difficulty"] == DifficultyDistribution().model_dump()


def test_structurally_missing_distribution_keeps_the_card_ok():
    bundle = SnapshotBundle(
        github=github_fixture(), solvedac=_boj_unknown(), jungol=_jungol_unknown()
    )
    summary = build_summary(ProfileInput(github="octocat", boj="baek", jungol="jo"), bundle, _TS)
    assert summary.overall_status is PlatformStatus.OK


# --- depth ------------------------------------------------------------------


def test_a_few_leetcode_hards_do_not_drag_an_unknown_boj_depth_down():
    # The regression this change exists for: BOJ Gold I with an unknown
    # distribution plus 3 LeetCode hards. Treating the unknown BOJ bands as 0
    # made the hard component log(3)/log(401) ~ 23 and averaged it with the
    # rating, pulling Depth far below what the tier alone says.
    rating_only = _algo_depth([_boj_unknown().judge_view()])
    combined = _algo_depth([_boj_unknown().judge_view(), _leetcode(hard=3).judge_view()])
    assert rating_only == pytest.approx(50.0)
    assert combined >= rating_only


def test_known_hard_volume_still_counts_when_it_beats_the_rating():
    # Known hard volume is a lower bound on the true total, so when it already
    # outweighs the rating, it is the score (the stronger signal wins).
    views = [_boj_unknown(tier=8).judge_view(), _leetcode(hard=300).judge_view()]
    rating_only = _algo_depth(views[:1])
    assert _algo_depth(views) == log_score(300, 400)
    assert _algo_depth(views) > rating_only


def test_unknown_only_profile_scores_on_rating_alone():
    assert _algo_depth([_boj_unknown(tier=21).judge_view()]) == pytest.approx(70.0)


@pytest.mark.parametrize(
    "bundle",
    [
        full_bundle(),
        SnapshotBundle(solvedac=solvedac_fixture()),
        SnapshotBundle(leetcode=leetcode_fixture()),
        SnapshotBundle(jungol=jungol_fixture()),
        SnapshotBundle(solvedac=solvedac_fixture(), leetcode=_leetcode(hard=3)),
        SnapshotBundle(leetcode=_leetcode(hard=0)),
    ],
    ids=["demo", "solvedac", "leetcode", "jungol", "solvedac+lc", "lc-no-hard"],
)
def test_complete_data_depth_never_drops_below_the_old_average(bundle: SnapshotBundle):
    # 0.7.0 replaced the average with the stronger of the two signals, so a
    # profile with both can only move up, and one with a single signal stays put.
    judges = bundle.judges()
    assert all(j.hard_volume is not None for j in judges)
    assert _algo_depth(judges) >= _legacy_algo_depth(judges)


@pytest.mark.parametrize(
    "added",
    [_boj_unknown(), _boj_unknown(tier=3, solved=40), _boj_unknown(tier=28, solved=4000)],
    ids=["mid", "low", "high"],
)
@pytest.mark.parametrize(
    "base",
    [
        SnapshotBundle(github=github_fixture()),
        SnapshotBundle(github=github_fixture(), leetcode=leetcode_fixture()),
        SnapshotBundle(github=github_fixture(), jungol=jungol_fixture()),
        SnapshotBundle(github=github_fixture(), jungol=_jungol_unknown()),
        SnapshotBundle(),
    ],
    ids=["github", "github+lc", "github+jungol", "github+jungol-unknown", "empty"],
)
def test_adding_an_unknown_distribution_judge_never_lowers_scores(
    base: SnapshotBundle, added: SolvedAcSnapshot
):
    linked = base.model_copy(update={"solvedac": added})
    before, after = compute_axis_scores(base), compute_axis_scores(linked)
    assert after.problem_solving >= before.problem_solving
    assert after.depth >= before.depth
    assert compute_confidence(linked) >= compute_confidence(base)


# --- confidence -------------------------------------------------------------


def test_confidence_ignores_whether_the_distribution_is_known():
    # Confidence measures how much verifiable volume backs the profile (status
    # and solved count); the band breakdown never fed it. A structurally missing
    # distribution must neither cost nor earn confidence.
    known = _boj_unknown().model_copy(
        update={
            "difficulty_available": True,
            "difficulty": DifficultyDistribution(silver=300, gold=200, platinum=100),
        }
    )
    base = SnapshotBundle(github=github_fixture())
    assert compute_confidence(base.model_copy(update={"solvedac": _boj_unknown()})) == (
        compute_confidence(base.model_copy(update={"solvedac": known}))
    )
