"""Depth is monotone over the whole input space, not just a handful of fixtures.

Algorithmic depth has two signals: the best rating evidence across judges (R)
and the summed hard-problem volume, saturated as L = log_score(hard, 400). Up to
0.6.0 they were *averaged, each only when present*, which made linking a judge
or solving one more problem able to LOWER Depth (a new component joining the
average at a lower value). These tests pin the two required properties
exhaustively:

(a) adding a judge never lowers algo depth, Depth, or the overall score;
(b) a judge's own numbers growing (solves, hard solves, tier/rating) never
    lowers them either;

plus the migration constraint that no profile scores below the 0.6.0 formula.

The grids are exhaustive over JudgeView-level inputs, and seeded-random over
real snapshots (so platform ``judge_view()`` formulas are covered end to end).
"""

from __future__ import annotations

import itertools
import random
from datetime import UTC, datetime

import pytest

from codemaru.core.normalization import log_score, round_to, weighted_average
from codemaru.core.scoring import _algo_depth, score_bundle
from codemaru.models.score import TIERS
from codemaru.models.snapshot import (
    DifficultyDistribution,
    GitHubSnapshot,
    JudgeView,
    JungOlSnapshot,
    LeetCodeSnapshot,
    LeetCodeSolved,
    PlatformStatus,
    SnapshotBundle,
    SolvedAcSnapshot,
)

_TS = datetime(2026, 12, 7, tzinfo=UTC)


def _legacy_0_6_0_algo_depth(judges: list[JudgeView]) -> float:
    """The 0.6.0 formula, kept verbatim as the no-regression reference."""
    usable = [j for j in judges if j.usable]
    components: list[tuple[float, float]] = []
    ratings = [j.rating_evidence for j in usable if j.rating_evidence is not None]
    rating = max(ratings) if ratings else 0.0
    if rating > 0:
        components.append((rating, 0.5))
    hard = sum(j.hard_volume for j in usable if j.hard_volume is not None)
    if hard > 0:
        components.append((log_score(hard, 400), 0.5))
    blended = weighted_average(components)
    if any(j.hard_volume is None for j in usable):
        return max(round_to(rating, 1), blended)
    return blended


# --- the two reported regressions ---------------------------------------------


def _lc(hard: int, rating: int | None = None, easy: int = 0) -> LeetCodeSnapshot:
    return LeetCodeSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        username="lc",
        solved=LeetCodeSolved(easy=easy, medium=0, hard=hard),
        contest_rating=rating,
    )


def _boj(tier: int, solved: int, dist: DifficultyDistribution | None = None) -> SolvedAcSnapshot:
    return SolvedAcSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        handle="boj",
        tier=tier,
        rating=0,
        solved_count=solved,
        class_level=0,
        difficulty=dist or DifficultyDistribution(),
        difficulty_available=dist is not None,
    )


def _jungol(tier: int, solved: int, dist: DifficultyDistribution | None = None) -> JungOlSnapshot:
    return JungOlSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        handle="jo",
        tier=tier,
        rating=0,
        solved_count=solved,
        difficulty=dist or DifficultyDistribution(),
        difficulty_available=dist is not None,
    )


def test_case1_linking_a_low_tier_judge_does_not_halve_a_hard_volume_depth():
    # An unrated LeetCode account with 260 hards scores on hard volume alone
    # (~92.8). Linking a low-tier BOJ account added a weak rating component to
    # the average and dropped algo depth to ~55.
    lc_only = [_lc(hard=260).judge_view()]
    with_boj = lc_only + [_boj(tier=5, solved=80).judge_view()]
    assert _algo_depth(lc_only) == pytest.approx(92.8)
    assert _algo_depth(with_boj) >= _algo_depth(lc_only)


def test_case1_same_with_a_known_distribution_judge():
    lc_only = [_lc(hard=260).judge_view()]
    with_boj = lc_only + [
        _boj(tier=5, solved=80, dist=DifficultyDistribution(bronze=80)).judge_view()
    ]
    assert _algo_depth(with_boj) >= _algo_depth(lc_only)


def test_case2_solving_the_first_hard_problem_does_not_lower_a_rating_only_depth():
    # Rated LeetCode account (1500 -> evidence 15.0) with no hard solves scores
    # on rating alone. Its first hard solve created a hard component of
    # log(2)/log(401) ~ 11.6, and the average fell below 15.
    before = _algo_depth([_lc(hard=0, rating=1500).judge_view()])
    after = _algo_depth([_lc(hard=1, rating=1500).judge_view()])
    assert before == pytest.approx(15.0)
    assert after >= before


def test_case2_across_judges():
    # The same shape split across platforms: a BOJ tier, then a LeetCode
    # account with a single hard.
    before = _algo_depth([_boj(tier=20, solved=0).judge_view()])
    after = _algo_depth([_boj(tier=20, solved=0).judge_view(), _lc(hard=1).judge_view()])
    assert after >= before


# --- exhaustive JudgeView grid ------------------------------------------------

_RATINGS: list[float | None] = [None, 0.0, 3.3, 15.0, 37.4, 50.0, 86.7, 100.0]
_HARDS: list[float | None] = [None, 0.0, 0.3, 1.0, 3.0, 12.6, 50.0, 260.0, 400.0, 5000.0]
_STATUSES = [PlatformStatus.OK, PlatformStatus.PARTIAL, PlatformStatus.UNAVAILABLE]


def _view(rating: float | None, hard: float | None, status: PlatformStatus) -> JudgeView:
    return JudgeView(
        platform="x",
        handle="x",
        status=status,
        solved_count=0 if hard == 0.0 else 1,
        rating_evidence=rating,
        hard_volume=hard,
    )


_VIEWS = [_view(r, h, s) for r in _RATINGS for h in _HARDS for s in _STATUSES]
# A smaller pool for the base sets, so two-judge bases stay tractable.
_BASE_VIEWS = [_view(r, h, s) for r in _RATINGS for h in _HARDS for s in _STATUSES[:2]]
_BASES: list[list[JudgeView]] = [[]] + [[v] for v in _BASE_VIEWS]
_BASES += [list(pair) for pair in itertools.combinations(_BASE_VIEWS[::3], 2)]


def test_grid_adding_any_judge_never_lowers_algo_depth():
    for base in _BASES:
        before = _algo_depth(base)
        for added in _VIEWS:
            after = _algo_depth([*base, added])
            assert after >= before, (base, added, before, after)


def _grows(value: float | None, pool: list[float | None]) -> list[float | None]:
    """Every value in ``pool`` that is a (weak) increase over ``value``.

    None means "no signal / unknown", the bottom of the order: any number is an
    increase over it. A known hard volume becoming None is NOT an increase in
    general, but it is exactly what a solved.ac v4 / JungOl account does when
    its solved count goes from 0 to 1 (0.0 known -> None unknown), so 0.0 -> None
    is included.
    """
    if value is None:
        return [v for v in pool if v is not None]
    out: list[float | None] = [v for v in pool if v is not None and v >= value]
    if value == 0.0:
        out.append(None)
    return out


def test_grid_a_judge_growing_never_lowers_algo_depth():
    for base in _BASES:
        for i, judge in enumerate(base):
            before = _algo_depth(base)
            for r in _grows(judge.rating_evidence, _RATINGS) + [judge.rating_evidence]:
                for h in _grows(judge.hard_volume, _HARDS) + [judge.hard_volume]:
                    grown = [*base[:i], _view(r, h, judge.status), *base[i + 1 :]]
                    after = _algo_depth(grown)
                    assert after >= before, (base, i, r, h, before, after)


def test_grid_no_profile_scores_below_the_0_6_0_formula():
    for base in _BASES:
        for added in _VIEWS:
            judges = [*base, added]
            assert _algo_depth(judges) >= _legacy_0_6_0_algo_depth(judges), judges


def test_single_signal_profiles_are_unchanged():
    # Only one signal present: the score is that signal, exactly as before.
    for rating in _RATINGS:
        judges = [_view(rating, 0.0, PlatformStatus.OK)]
        assert _algo_depth(judges) == _legacy_0_6_0_algo_depth(judges)
    for hard in _HARDS:
        judges = [_view(None, hard, PlatformStatus.OK)]
        assert _algo_depth(judges) == _legacy_0_6_0_algo_depth(judges)


def test_algo_depth_is_the_stronger_signal():
    # Either signal alone proves depth, the same way Depth takes the max of the
    # algorithmic and project pillars.
    views = [_view(50.0, None, PlatformStatus.OK), _lc(hard=260).judge_view()]
    assert _algo_depth(views) == pytest.approx(92.8)
    views = [_view(86.7, 3.0, PlatformStatus.OK)]
    assert _algo_depth(views) == pytest.approx(86.7)


# --- seeded-random snapshots, end to end --------------------------------------


def _github(rng: random.Random) -> GitHubSnapshot:
    return GitHubSnapshot(
        status=PlatformStatus.OK,
        fetched_at=_TS,
        login="gh",
        public_repos=rng.choice([0, 5, 30, 90]),
        total_stars=rng.choice([0, 10, 400, 9000]),
        total_forks=rng.choice([0, 3, 100, 1500]),
        followers=rng.choice([0, 10, 300, 5000]),
        total_commits=rng.choice([0, 100, 1500, 4000]),
        total_pull_requests=rng.choice([0, 20, 300]),
        total_issues=rng.choice([0, 20, 200]),
        total_reviews=rng.choice([0, 20, 300]),
        contributed_repos=rng.choice([0, 5, 60]),
        active_days=rng.choice([0, 60, 200, 360]),
        longest_streak=rng.choice([0, 10, 120]),
        language_count=rng.choice([0, 1, 5, 12]),
        top_owned_repo_stars=rng.choice([0, 15, 800, 20000]),
        top_owned_repo_forks=rng.choice([0, 3, 200, 5000]),
    )


def _dist(rng: random.Random) -> DifficultyDistribution | None:
    if rng.random() < 0.5:
        return None
    return DifficultyDistribution(
        bronze=rng.choice([0, 50, 300]),
        silver=rng.choice([0, 50, 600]),
        gold=rng.choice([0, 10, 900]),
        platinum=rng.choice([0, 3, 700]),
        diamond=rng.choice([0, 1, 300]),
        ruby=rng.choice([0, 1, 100]),
    )


def _random_boj(rng: random.Random) -> SolvedAcSnapshot:
    return _boj(rng.randint(0, 30), rng.choice([0, 1, 40, 229, 1500, 4000]), _dist(rng))


def _random_jungol(rng: random.Random) -> JungOlSnapshot:
    return _jungol(rng.randint(0, 30), rng.choice([0, 1, 60, 400]), _dist(rng))


def _random_lc(rng: random.Random) -> LeetCodeSnapshot:
    return _lc(
        hard=rng.choice([0, 1, 3, 50, 260, 900]),
        rating=rng.choice([None, 1200, 1450, 1800, 2400, 3300]),
        easy=rng.choice([0, 2, 300]),
    )


def _random_bundle(rng: random.Random) -> SnapshotBundle:
    return SnapshotBundle(
        github=_github(rng) if rng.random() < 0.7 else None,
        solvedac=_random_boj(rng) if rng.random() < 0.5 else None,
        leetcode=_random_lc(rng) if rng.random() < 0.5 else None,
        jungol=_random_jungol(rng) if rng.random() < 0.5 else None,
    )


def _assert_not_lower(before: SnapshotBundle, after: SnapshotBundle) -> None:
    b, a = score_bundle(before), score_bundle(after)
    assert _algo_depth(after.judges()) >= _algo_depth(before.judges()), (before, after)
    assert a.axes.depth >= b.axes.depth, (before, after)
    assert a.overall >= b.overall, (before, after)
    assert TIERS.index(a.tier) >= TIERS.index(b.tier), (before, after)


@pytest.mark.parametrize("seed", list(range(40)))
def test_random_linking_a_judge_never_lowers_depth_or_overall(seed: int):
    rng = random.Random(seed)
    for _ in range(25):
        base = _random_bundle(rng)
        for field, make in (
            ("solvedac", _random_boj),
            ("leetcode", _random_lc),
            ("jungol", _random_jungol),
        ):
            if getattr(base, field) is None:
                _assert_not_lower(base, base.model_copy(update={field: make(rng)}))


def _grow_boj(s: SolvedAcSnapshot, rng: random.Random) -> SolvedAcSnapshot:
    d = s.difficulty
    grown_dist = d.model_copy(
        update={k: getattr(d, k) + rng.choice([0, 1, 30]) for k in type(d).model_fields}
    )
    return s.model_copy(
        update={
            "tier": min(30, s.tier + rng.choice([0, 1, 5])),
            "solved_count": s.solved_count + rng.choice([0, 1, 100]),
            "difficulty": grown_dist if s.difficulty_available else d,
        }
    )


def _grow_jungol(s: JungOlSnapshot, rng: random.Random) -> JungOlSnapshot:
    d = s.difficulty
    grown_dist = d.model_copy(
        update={k: getattr(d, k) + rng.choice([0, 1, 30]) for k in type(d).model_fields}
    )
    return s.model_copy(
        update={
            "tier": min(30, s.tier + rng.choice([0, 1, 5])),
            "solved_count": s.solved_count + rng.choice([0, 1, 100]),
            "difficulty": grown_dist if s.difficulty_available else d,
        }
    )


def _grow_lc(s: LeetCodeSnapshot, rng: random.Random) -> LeetCodeSnapshot:
    rating = s.contest_rating
    if rating is None:
        rating = rng.choice([None, 1200, 1700])
    else:
        rating += rng.choice([0, 1, 300])
    solved = LeetCodeSolved(
        easy=s.solved.easy + rng.choice([0, 1, 50]),
        medium=s.solved.medium + rng.choice([0, 1, 50]),
        hard=s.solved.hard + rng.choice([0, 1, 50]),
    )
    return s.model_copy(update={"contest_rating": rating, "solved": solved})


@pytest.mark.parametrize("seed", list(range(40)))
def test_random_a_judge_growing_never_lowers_depth_or_overall(seed: int):
    rng = random.Random(10_000 + seed)
    for _ in range(25):
        base = _random_bundle(rng)
        update: dict[str, object] = {}
        if base.solvedac is not None:
            update["solvedac"] = _grow_boj(base.solvedac, rng)
        if base.leetcode is not None:
            update["leetcode"] = _grow_lc(base.leetcode, rng)
        if base.jungol is not None:
            update["jungol"] = _grow_jungol(base.jungol, rng)
        _assert_not_lower(base, base.model_copy(update=update))


@pytest.mark.parametrize("seed", list(range(20)))
def test_random_no_bundle_scores_below_the_0_6_0_formula(seed: int):
    rng = random.Random(20_000 + seed)
    for _ in range(50):
        judges = _random_bundle(rng).judges()
        assert _algo_depth(judges) >= _legacy_0_6_0_algo_depth(judges)
