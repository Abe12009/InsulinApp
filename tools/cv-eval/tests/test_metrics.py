"""Metric behaviour, on SYNTHETIC predictions only.

Every number below is constructed so the expected answer is calculable by hand. No model, no
dataset, no photograph is involved anywhere in this suite.
"""

from __future__ import annotations

import pytest

from cv_eval.metrics import (
    ScoredMeal,
    carb_error,
    dose_error,
    dose_error_sweep,
    interval_quality,
    percentile_nearest_rank,
)


def meal(
    true_g: float,
    pred_g: float,
    low: float | None = None,
    high: float | None = None,
    dish_id: str = "khobz",
    meal_id: str = "m",
) -> ScoredMeal:
    return ScoredMeal(
        meal_id=meal_id,
        dish_id=dish_id,
        true_carbs_g=true_g,
        predicted_carbs_g=pred_g,
        interval_low_g=low if low is not None else pred_g,
        interval_high_g=high if high is not None else pred_g,
    )


# --------------------------------------------------------------------------------------
# Carbohydrate error
# --------------------------------------------------------------------------------------


class TestCarbError:
    def test_a_perfect_predictor_scores_zero_on_everything(self) -> None:
        stats = carb_error([meal(60, 60), meal(30, 30)])
        assert stats.mae_g == 0
        assert stats.bias_g == 0
        assert stats.mape_percent == 0

    def test_a_consistently_high_predictor_shows_positive_bias(self) -> None:
        # +10 g on every meal: MAE and bias coincide, and the sign says "overdose".
        stats = carb_error([meal(50, 60), meal(80, 90), meal(20, 30)])
        assert stats.mae_g == pytest.approx(10)
        assert stats.bias_g == pytest.approx(10)

    def test_a_consistently_low_predictor_shows_negative_bias(self) -> None:
        stats = carb_error([meal(50, 40), meal(80, 70)])
        assert stats.bias_g == pytest.approx(-10)

    def test_a_symmetric_predictor_has_real_error_but_near_zero_bias(self) -> None:
        # THE point of reporting both: this predictor is wrong by 20 g every time, yet its bias is
        # zero. A report showing only bias would call it perfect.
        stats = carb_error([meal(50, 70), meal(50, 30)])
        assert stats.mae_g == pytest.approx(20)
        assert stats.bias_g == pytest.approx(0)

    def test_mape_punishes_small_meals_where_mae_does_not(self) -> None:
        # Same 10 g error on a 20 g snack and a 200 g meal.
        small = carb_error([meal(20, 30)])
        large = carb_error([meal(200, 210)])
        assert small.mae_g == large.mae_g
        assert small.mape_percent == pytest.approx(50)
        assert large.mape_percent == pytest.approx(5)

    def test_zero_carb_meals_are_excluded_from_mape_and_counted(self) -> None:
        stats = carb_error([meal(0, 10), meal(100, 110)])
        assert stats.mape_excluded_zero_carb == 1
        assert stats.mape_percent == pytest.approx(10)  # from the 100 g meal only
        assert stats.mae_g == pytest.approx(10)  # but MAE still uses both

    def test_mape_is_none_when_every_meal_is_zero_carb(self) -> None:
        stats = carb_error([meal(0, 5), meal(0, 2)])
        assert stats.mape_percent is None
        assert stats.mape_excluded_zero_carb == 2
        assert "n/a" in dict(stats.as_rows())["MAPE"]

    def test_no_meals_is_an_error_not_a_zero(self) -> None:
        with pytest.raises(ValueError):
            carb_error([])


# --------------------------------------------------------------------------------------
# Interval quality
# --------------------------------------------------------------------------------------


class TestIntervalQuality:
    def test_coverage_counts_meals_inside_the_interval(self) -> None:
        stats = interval_quality(
            [meal(60, 60, 50, 70), meal(60, 60, 70, 90), meal(60, 60, 55, 65)]
        )
        assert stats.coverage == pytest.approx(2 / 3)

    def test_interval_bounds_are_inclusive(self) -> None:
        assert interval_quality([meal(50, 60, 50, 70)]).coverage == 1.0
        assert interval_quality([meal(70, 60, 50, 70)]).coverage == 1.0

    def test_a_gamed_interval_shows_perfect_coverage_and_a_useless_width(self) -> None:
        # The case this metric pairing exists for: predict 0-400 g for everything and coverage is
        # 100%. Reported on its own that looks excellent; reported with width it is obviously junk.
        gamed = [meal(t, 200, 0, 400) for t in (10, 60, 120, 250, 390)]
        stats = interval_quality(gamed)
        assert stats.coverage == 1.0
        assert stats.mean_width_g == pytest.approx(400)
        assert stats.p95_width_g == pytest.approx(400)
        assert stats.max_width_g == pytest.approx(400)

    def test_a_tight_honest_interval_trades_coverage_for_width(self) -> None:
        honest = [meal(60, 60, 55, 65), meal(60, 60, 55, 65), meal(90, 60, 55, 65)]
        stats = interval_quality(honest)
        assert stats.coverage == pytest.approx(2 / 3)
        assert stats.mean_width_g == pytest.approx(10)

    def test_coverage_and_width_cannot_be_obtained_separately(self) -> None:
        # Enforced by the type, not by convention: one call returns both.
        stats = interval_quality([meal(60, 60, 50, 70)])
        assert hasattr(stats, "coverage") and hasattr(stats, "mean_width_g")


# --------------------------------------------------------------------------------------
# Dose error
# --------------------------------------------------------------------------------------


class TestDoseError:
    def test_a_carb_error_too_small_to_dial_is_zero_dose_error(self) -> None:
        # 2 g at ICR 12 is 0.17 U - below half a pen step, so the pen cannot express it.
        stats = dose_error([meal(60, 62)], icr_g_per_u=12, increment_u=0.5)
        assert stats.mean_u == 0

    def test_the_same_carb_error_is_worse_at_a_lower_ratio(self) -> None:
        # The same 40 g error. At ICR 5 it is 8 U; at ICR 15 the unrounded figure is 2.67 U but the
        # measured answer is 3.0, because each dose is rounded separately: 100/15 = 6.67 -> 6.5 and
        # 140/15 = 9.33 -> 9.5. Rounding can widen the gap as well as hide it, which is the reason
        # this metric rounds the two doses rather than the difference.
        at_5 = dose_error([meal(100, 140)], icr_g_per_u=5, increment_u=0.5)
        at_15 = dose_error([meal(100, 140)], icr_g_per_u=15, increment_u=0.5)
        assert at_5.mean_u == pytest.approx(8.0)
        assert at_15.mean_u == pytest.approx(3.0)
        assert at_5.mean_u > at_15.mean_u

    def test_rounding_happens_before_the_difference(self) -> None:
        # true 60 -> 60/8 = 7.5 -> ties DOWN -> 7.5 is an exact multiple, stays 7.5
        # pred 64 -> 64/8 = 8.0 -> 8.0
        stats = dose_error([meal(60, 64)], icr_g_per_u=8, increment_u=0.5)
        assert stats.mean_u == pytest.approx(0.5)

    def test_a_whole_unit_pen_hides_an_error_a_half_unit_pen_shows(self) -> None:
        # 60 vs 66 at ICR 12 is 5.0 vs 5.5 U. A half-unit pen can dial that difference; a whole-unit
        # pen cannot - 5.5 is an exact tie and ties round DOWN, so both doses become 5 U and the
        # measured dose error is zero. The carb error has not improved; the pen simply cannot express
        # it. That is why every figure is reported per increment and never pooled.
        half = dose_error([meal(60, 66)], icr_g_per_u=12, increment_u=0.5)
        whole = dose_error([meal(60, 66)], icr_g_per_u=12, increment_u=1.0)
        assert half.mean_u == pytest.approx(0.5)
        assert whole.mean_u == pytest.approx(0.0)

    def test_shares_above_thresholds_are_strict(self) -> None:
        # Errors of exactly 1 U and exactly 2 U are NOT above the thresholds.
        meals = [meal(0, 12), meal(0, 24), meal(0, 36)]  # 1 U, 2 U, 3 U at ICR 12
        stats = dose_error(meals, icr_g_per_u=12, increment_u=0.5)
        assert stats.share_above[1.0] == pytest.approx(2 / 3)  # the 2 U and 3 U meals
        assert stats.share_above[2.0] == pytest.approx(1 / 3)  # the 3 U meal only

    def test_p95_exposes_a_tail_the_mean_hides(self) -> None:
        # Eighteen perfect meals and two catastrophes: a mean of 1 U reads as tolerable, while P95
        # says one meal in ten is 10 U out.
        meals = [meal(60, 60) for _ in range(18)] + [meal(60, 180), meal(60, 180)]
        stats = dose_error(meals, icr_g_per_u=12, increment_u=0.5)
        assert stats.mean_u == pytest.approx(1.0)
        assert stats.p95_u == pytest.approx(10.0)
        assert stats.max_u == pytest.approx(10.0)

    def test_p95_by_nearest_rank_does_not_see_a_single_outlier_in_twenty(self) -> None:
        # Worth knowing before trusting a P95: with n=20, nearest rank picks the 19th value, so ONE
        # bad meal out of twenty shows as P95 = 0 while max shows it. That is a property of the
        # statistic, not a bug - it is also why max is reported alongside.
        meals = [meal(60, 60) for _ in range(19)] + [meal(60, 180)]
        stats = dose_error(meals, icr_g_per_u=12, increment_u=0.5)
        assert stats.p95_u == pytest.approx(0.0)
        assert stats.max_u == pytest.approx(10.0)

    def test_the_sweep_covers_every_ratio_and_increment_pair(self) -> None:
        sweep = dose_error_sweep([meal(60, 70)])
        assert len(sweep) == 4 * 2
        assert {(d.icr_g_per_u, d.increment_u) for d in sweep} == {
            (icr, inc) for icr in (5.0, 8.0, 12.0, 15.0) for inc in (0.5, 1.0)
        }

    def test_a_nonsense_ratio_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            dose_error([meal(60, 60)], icr_g_per_u=0, increment_u=0.5)


# --------------------------------------------------------------------------------------
# Percentile
# --------------------------------------------------------------------------------------


class TestPercentile:
    def test_nearest_rank_returns_a_value_that_actually_occurred(self) -> None:
        values = [1.0, 2.0, 3.0, 4.0, 100.0]
        assert percentile_nearest_rank(values, 95) in values

    def test_p100_is_the_maximum(self) -> None:
        assert percentile_nearest_rank([3.0, 1.0, 2.0], 100) == 3.0

    def test_a_low_percentile_does_not_fall_off_the_start(self) -> None:
        assert percentile_nearest_rank([5.0, 1.0, 9.0], 1) == 1.0

    def test_single_value(self) -> None:
        assert percentile_nearest_rank([7.0], 95) == 7.0

    @pytest.mark.parametrize("bad", [0, -5, 101])
    def test_a_percentile_outside_the_range_is_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError):
            percentile_nearest_rank([1.0, 2.0], bad)

    def test_empty_is_an_error(self) -> None:
        with pytest.raises(ValueError):
            percentile_nearest_rank([], 95)
