"""Mutation check on both interval methods and the tail gate.

Companion to test_mutation.py, same discipline: for each piece of logic, write the plausible BUG and
assert it produces a different answer on the fixtures.

An interval is easy to write so that it produces plausible-looking numbers and wrong widths, and the
dangerous direction is always the narrow one - a too-tight interval claims precision the data does not
support, which is exactly the failure the intervals were added to prevent. The Clopper-Pearson mutants
below include the two that the switch away from the bootstrap was made to fix.
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from cv_eval.bootstrap import bootstrap_intervals
from cv_eval.coverage import MIN_SAMPLES_PER_DISH
from cv_eval.intervals import (
    CONFIDENCE_LEVEL,
    binomial_tail_at_least,
    binomial_tail_at_most,
    clopper_pearson,
)
from cv_eval.metrics import (
    MIN_SAMPLES_FOR_TAIL_CLAIM,
    TAIL_NOT_RELIABLE,
    ScoredMeal,
    carb_error,
    describe_p95,
    dose_error,
    percentile_nearest_rank,
)


def meal(true_g: float, pred_g: float, index: int = 0) -> ScoredMeal:
    return ScoredMeal(
        meal_id=f"m{index}",
        dish_id="khobz",
        true_carbs_g=true_g,
        predicted_carbs_g=pred_g,
        interval_low_g=pred_g - 10,
        interval_high_g=pred_g + 10,
    )


MEAN = {"mean": lambda sample: sum(sample) / len(sample)}
MAE = {"mae": lambda sample: carb_error(list(sample)).mae_g}

#: Skewed on purpose: on a symmetric sample the percentile and normal-approximation mutants agree, and
#: the fixture would prove nothing.
SKEWED = [1.0] * 30 + [50.0, 80.0, 120.0]


def _resample_means(draw, sample, resamples: int) -> list[float]:
    """Resample distribution of the mean under a given (buggy) draw strategy."""
    return [sum(draw(sample)) / len(sample) for _ in range(resamples)]


def _with_replacement(rng: random.Random):
    return lambda sample: [sample[rng.randrange(len(sample))] for _ in range(len(sample))]


class TestBootstrapMutants:
    def test_resampling_without_replacement_collapses_every_interval(self) -> None:
        # Each resample becomes the original sample reordered, so the mean never moves and every
        # interval has zero width. This mutant makes the whole feature silently useless.
        rng = random.Random(1)

        def shuffled(sample: list[float]) -> list[float]:
            copy = list(sample)
            rng.shuffle(copy)
            return copy

        mutant = _resample_means(shuffled, SKEWED, 400)
        assert min(mutant) == pytest.approx(max(mutant))

        real = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=400)["mean"]
        assert real.width > 0

    def test_the_global_rng_instead_of_a_seeded_instance_is_not_reproducible(self) -> None:
        # Two runs of the report would publish different intervals from identical data, and nobody
        # could tell a real change from noise.
        def unseeded(sample: list[float]) -> list[float]:
            return [random.choice(sample) for _ in range(len(sample))]

        assert _resample_means(unseeded, SKEWED, 200) != _resample_means(unseeded, SKEWED, 200)

        first = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=200)
        second = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=200)
        assert first == second

    def test_a_normal_approximation_cannot_reproduce_an_asymmetric_interval(self) -> None:
        # mean +- 1.96 sd of the resample distribution is symmetric by construction. The percentile
        # interval on skewed data is not, and that asymmetry is the information being reported.
        real = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=600)["mean"]
        distribution = _resample_means(_with_replacement(random.Random(2)), SKEWED, 600)
        centre = sum(distribution) / len(distribution)
        spread = statistics.pstdev(distribution)

        mutant_low = centre - 1.96 * spread
        assert real.low != pytest.approx(mutant_low, abs=0.05)
        assert (real.high - centre) != pytest.approx(centre - real.low, abs=0.05)

    def test_trimming_each_tail_by_the_full_alpha_gives_a_90_percent_interval(self) -> None:
        # [alpha, 1-alpha] rather than [alpha/2, 1-alpha/2]: a 90 % interval wearing a 95 % label.
        real = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=800)["mean"]
        distribution = _resample_means(_with_replacement(random.Random(3)), SKEWED, 800)
        mutant_width = percentile_nearest_rank(distribution, 95) - percentile_nearest_rank(
            distribution, 5
        )
        assert mutant_width < real.width

    def test_a_resample_smaller_than_the_sample_inflates_the_width(self) -> None:
        # Drawing n/2 values per resample measures the variability of a dataset half the size.
        real = bootstrap_intervals(SKEWED, MEAN, seed_key="k", resamples=600)["mean"]
        rng = random.Random(4)
        half = len(SKEWED) // 2
        distribution = [
            sum(SKEWED[rng.randrange(len(SKEWED))] for _ in range(half)) / half for _ in range(600)
        ]
        mutant_width = percentile_nearest_rank(distribution, 97.5) - percentile_nearest_rank(
            distribution, 2.5
        )
        assert mutant_width > real.width

    def test_resampling_component_rows_instead_of_meals_understates_the_width(self) -> None:
        # A three-component tagine counted as three independent observations. Emulated by tripling the
        # sample, which is what row-level resampling would effectively see.
        meals = [meal(60, 60 + (i % 5) * 6, i) for i in range(30)]
        by_meal = bootstrap_intervals(meals, MAE, seed_key="k", resamples=400)["mae"]
        by_row = bootstrap_intervals(
            [m for m in meals for _ in range(3)], MAE, seed_key="k", resamples=400
        )["mae"]
        assert by_row.width < by_meal.width

    def test_dropping_the_degenerate_flag_claims_false_certainty(self) -> None:
        # Without the flag, "share above 2 U: 0.0 % [0.0, 0.0]" reads as a firmly established zero
        # rather than as an event the bootstrap never saw and therefore cannot bound.
        interval = bootstrap_intervals([3.0] * 25, MEAN, seed_key="k", resamples=200)["mean"]
        assert interval.degenerate
        assert interval.width == 0
        assert (not interval.degenerate and interval.width == 0) is False


class TestTailGateMutants:
    def test_gating_on_the_point_estimate_threshold_publishes_an_unreliable_p95(self) -> None:
        # Using MIN_SAMPLES_PER_DISH (20) where MIN_SAMPLES_FOR_TAIL_CLAIM (40) belongs. At n=25 the
        # real code withholds; the mutant publishes a tail figure resting on 25 observations.
        assert TAIL_NOT_RELIABLE in describe_p95(4.0, 25)
        assert describe_p95(4.0, 25, minimum=MIN_SAMPLES_PER_DISH) == "4.00"

    def test_an_exclusive_gate_withholds_at_exactly_the_threshold(self) -> None:
        n = MIN_SAMPLES_FOR_TAIL_CLAIM
        assert describe_p95(4.0, n) == "4.00"
        assert (not n > MIN_SAMPLES_FOR_TAIL_CLAIM) is True, "n > minimum would withhold here"

    def test_putting_max_through_the_same_gate_would_hide_the_one_bad_meal(self) -> None:
        # Max is deliberately never gated. If it were, a 20-meal set with one catastrophe would report
        # nothing at all about it - the exact failure both figures exist to prevent.
        meals = [meal(60, 60, i) for i in range(19)] + [meal(60, 180, 19)]
        stats = dose_error(meals, icr_g_per_u=12, increment_u=0.5)
        assert stats.max_u == pytest.approx(10.0)
        assert TAIL_NOT_RELIABLE in describe_p95(stats.p95_u, stats.n)
        assert TAIL_NOT_RELIABLE in describe_p95(stats.max_u, stats.n), (
            "the mutant gates max too, hiding the only visible evidence of the bad meal"
        )


class TestClopperPearsonMutants:
    """Plausible bugs in the exact binomial interval.

    The first two are the ones this method was introduced to fix: both produce a zero-width interval at a
    zero count, which is the failure that made the bootstrap unusable for a safety threshold.
    """

    TAIL = (1 - CONFIDENCE_LEVEL) / 2

    def test_a_wald_interval_collapses_to_zero_width_at_a_zero_count(self) -> None:
        # The textbook normal approximation, p +- 1.96 * sqrt(p(1-p)/n). At p = 0 the standard error is
        # 0, so the interval is exactly [0, 0] - the same uselessness as the bootstrap, reached by a
        # different route, and the single best argument for an exact method.
        events, trials = 0, 25
        share = events / trials
        spread = math.sqrt(share * (1 - share) / trials)
        mutant_low, mutant_high = share - 1.96 * spread, share + 1.96 * spread
        assert mutant_low == 0.0 and mutant_high == 0.0

        real = clopper_pearson(events, trials)
        assert real.high == pytest.approx(0.1372, abs=1e-4)
        assert real.high > mutant_high

    def test_a_wald_interval_also_strays_outside_zero_and_one(self) -> None:
        # 1 of 25: the normal approximation puts the lower bound below zero, which is not a probability.
        events, trials = 1, 25
        share = events / trials
        spread = math.sqrt(share * (1 - share) / trials)
        assert share - 1.96 * spread < 0.0
        assert clopper_pearson(events, trials).low > 0.0

    def test_short_circuiting_a_zero_count_to_a_zero_interval(self) -> None:
        # The bug the brief forbids by name: "0 of 25" reported as [0, 0] and labelled unbounded.
        real = clopper_pearson(0, 25)
        assert (real.low, real.high) != (0.0, 0.0)
        assert real.low == 0.0  # the lower bound alone IS zero, which is correct
        assert real.degenerate is False

    def test_short_circuiting_a_full_count_to_a_unit_interval(self) -> None:
        real = clopper_pearson(25, 25)
        assert (real.low, real.high) != (1.0, 1.0)
        assert real.high == 1.0
        assert real.low == pytest.approx(0.8628, abs=1e-4)

    def test_trimming_each_tail_by_the_full_alpha_gives_a_90_percent_interval(self) -> None:
        # alpha rather than alpha/2 per tail. Same mutant as for the bootstrap, same consequence: a 90 %
        # interval wearing a 95 % label. Reproduced by asking for the level the mutant actually delivers.
        real = clopper_pearson(5, 40)
        mutant = clopper_pearson(5, 40, confidence=1 - 2 * self.TAIL * 2)
        assert mutant.width < real.width
        assert binomial_tail_at_least(5, 40, mutant.low) == pytest.approx(2 * self.TAIL, abs=1e-9)

    def test_summing_the_upper_tail_to_k_minus_one_shifts_the_bound(self) -> None:
        # P(X <= k) versus P(X <= k-1) is the classic off-by-one here, and it breaks the bracket: the
        # resulting upper bound can fall below the observed rate.
        events, trials = 5, 40
        real = clopper_pearson(events, trials)
        mutant_high = _invert_at_most(events - 1, trials, self.TAIL)
        assert mutant_high < real.high
        assert real.low <= events / trials <= real.high

    def test_swapping_the_two_tails_breaks_the_bracket(self) -> None:
        # Using P(X <= k) for the lower bound and P(X >= k) for the upper. The bounds end up on the wrong
        # sides of the point estimate, which is why bracketing is asserted over a whole sweep.
        events, trials = 5, 40
        real = clopper_pearson(events, trials)
        mutant_low = _invert_at_most(events, trials, self.TAIL)
        mutant_high = _invert_at_least(events, trials, self.TAIL)
        assert real.low <= events / trials <= real.high
        assert not mutant_low <= events / trials <= mutant_high

    def test_using_the_bootstrap_for_a_zero_event_share_is_degenerate(self) -> None:
        # The before-and-after, in one assertion. Same data, two methods: the bootstrap bounds nothing,
        # the exact interval bounds the rate below 17 %.
        zero_events = [0.0] * 20
        bootstrapped = bootstrap_intervals(
            zero_events, {"share": lambda s: sum(s) / len(s) * 100}, seed_key="k", resamples=200
        )["share"]
        assert bootstrapped.degenerate
        assert bootstrapped.width == 0

        exact = clopper_pearson(0, 20).scaled(100)
        assert not exact.degenerate
        assert exact.high == pytest.approx(16.84, abs=0.01)

    def test_a_point_estimate_with_no_interval_at_all_says_nothing_about_the_rate(self) -> None:
        # The state before this change: "0.0 %" on its own. Two very different datasets, same cell.
        assert clopper_pearson(0, 5).high > clopper_pearson(0, 100).high
        assert clopper_pearson(0, 5).high == pytest.approx(0.5218, abs=1e-4)
        assert clopper_pearson(0, 100).high == pytest.approx(0.0362, abs=1e-4)


def _invert_at_most(k: int, n: int, tail: float) -> float:
    """Bisection on P(X <= k | p) = tail, written out so the mutants above can misuse it deliberately."""
    low, high = 0.0, 1.0
    for _ in range(200):
        middle = (low + high) / 2
        if binomial_tail_at_most(k, n, middle) > tail:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _invert_at_least(k: int, n: int, tail: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(200):
        middle = (low + high) / 2
        if binomial_tail_at_least(k, n, middle) < tail:
            low = middle
        else:
            high = middle
    return (low + high) / 2
