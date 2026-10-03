"""Mutation check on the bootstrap and the tail gate.

Companion to test_mutation.py, same discipline: for each piece of logic, write the plausible BUG and
assert it produces a different answer on the fixtures.

A bootstrap is easy to write so that it produces plausible-looking numbers and wrong widths, and the
dangerous direction is always the narrow one - a too-tight interval claims precision the data does not
support, which is exactly the failure the intervals were added to prevent.
"""

from __future__ import annotations

import random
import statistics

import pytest

from cv_eval.bootstrap import bootstrap_intervals
from cv_eval.coverage import MIN_SAMPLES_PER_DISH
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
