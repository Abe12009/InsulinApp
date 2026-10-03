"""Mutation check on the metric code.

Same discipline as `packages/dosing-engine/differential/`: a passing suite proves the code does what
the tests say, but not that the tests would notice if the code were wrong. So for each metric this
defines the plausible BUG - the one a tired person would actually write - and asserts that the buggy
version produces a different number on the fixtures.

If a mutant and the real implementation agree, the fixture is degenerate and the corresponding test
in test_metrics.py is not earning its place.
"""

from __future__ import annotations

import math

import pytest

from cv_eval.metrics import (
    ScoredMeal,
    carb_error,
    dose_error,
    interval_quality,
    percentile_nearest_rank,
)
from cv_eval.rounding import carbs_to_units, round_to_increment
from cv_eval.validate_ground_truth import PLATE_MAX_PLAUSIBLE_G, validate_ground_truth

from .synthetic import csv_file
from .synthetic import row as validate_row


def meal(true_g: float, pred_g: float, low: float = 0.0, high: float = 0.0) -> ScoredMeal:
    return ScoredMeal(
        meal_id="m",
        dish_id="khobz",
        true_carbs_g=true_g,
        predicted_carbs_g=pred_g,
        interval_low_g=low,
        interval_high_g=high,
    )


#: Asymmetric on purpose: a dataset of symmetric errors would make the MAE/bias mutants agree.
MIXED = [meal(50, 70), meal(80, 70), meal(30, 45), meal(120, 100)]


class TestCarbErrorMutants:
    def test_mae_without_abs_collapses_into_bias(self) -> None:
        real = carb_error(MIXED).mae_g
        mutant = sum(m.predicted_carbs_g - m.true_carbs_g for m in MIXED) / len(MIXED)
        assert real != pytest.approx(mutant), "fixture cannot tell MAE from bias"

    def test_bias_with_abs_collapses_into_mae(self) -> None:
        real = carb_error(MIXED).bias_g
        mutant = sum(abs(m.predicted_carbs_g - m.true_carbs_g) for m in MIXED) / len(MIXED)
        assert real != pytest.approx(mutant), "fixture cannot tell bias from MAE"

    def test_bias_with_the_sign_flipped_is_detectable(self) -> None:
        # Swapping predicted and true is an easy slip, and it inverts the safety meaning: an
        # overdosing predictor would be reported as underdosing.
        real = carb_error(MIXED).bias_g
        mutant = sum(m.true_carbs_g - m.predicted_carbs_g for m in MIXED) / len(MIXED)
        assert real != pytest.approx(mutant)
        assert real == pytest.approx(-mutant)

    def test_mape_dividing_by_the_prediction_instead_of_the_truth(self) -> None:
        real = carb_error(MIXED).mape_percent
        mutant = (
            sum(
                abs(m.predicted_carbs_g - m.true_carbs_g) / m.predicted_carbs_g for m in MIXED
            )
            / len(MIXED)
            * 100
        )
        assert real is not None
        assert real != pytest.approx(mutant)

    def test_mape_treating_zero_carb_meals_as_zero_error_instead_of_excluding(self) -> None:
        with_zero = [*MIXED, meal(0, 25)]
        real = carb_error(with_zero).mape_percent
        # The mutant pretends a zero-carb meal contributed 0% error rather than excluding it,
        # which quietly dilutes the figure.
        contributions = [
            abs(m.predicted_carbs_g - m.true_carbs_g) / m.true_carbs_g
            for m in with_zero
            if m.true_carbs_g != 0
        ]
        mutant = sum(contributions) / len(with_zero) * 100
        assert real is not None
        assert real != pytest.approx(mutant)


class TestIntervalMutants:
    GAMED = [meal(t, 200, 0, 400) for t in (10, 60, 120, 250, 390)]
    TIGHT = [meal(60, 60, 55, 65), meal(90, 60, 55, 65)]

    def test_coverage_with_exclusive_bounds_differs_at_the_boundary(self) -> None:
        boundary = [meal(50, 60, 50, 70), meal(70, 60, 50, 70)]
        real = interval_quality(boundary).coverage
        mutant = sum(
            1 for m in boundary if m.interval_low_g < m.true_carbs_g < m.interval_high_g
        ) / len(boundary)
        assert real == 1.0
        assert real != pytest.approx(mutant), "fixture has no meals on the interval boundary"

    def test_width_as_the_half_width_is_detectable(self) -> None:
        real = interval_quality(self.GAMED).mean_width_g
        mutant = sum(
            (m.interval_high_g - m.interval_low_g) / 2 for m in self.GAMED
        ) / len(self.GAMED)
        assert real != pytest.approx(mutant)

    def test_reporting_coverage_alone_cannot_separate_the_gamed_and_honest_predictors(self) -> None:
        # The justification for pairing the two metrics, asserted rather than claimed: on coverage
        # alone the useless predictor WINS. Only width distinguishes them.
        gamed = interval_quality(self.GAMED)
        tight = interval_quality(self.TIGHT)
        assert gamed.coverage > tight.coverage
        assert gamed.mean_width_g > tight.mean_width_g * 10


class TestDoseErrorMutants:
    SPREAD = [meal(60, 66), meal(60, 62), meal(60, 120), meal(60, 60)]

    def test_skipping_the_rounding_overstates_small_errors(self) -> None:
        real = dose_error(self.SPREAD, icr_g_per_u=12, increment_u=0.5).mean_u
        mutant = sum(
            abs(m.predicted_carbs_g / 12 - m.true_carbs_g / 12) for m in self.SPREAD
        ) / len(self.SPREAD)
        assert real != pytest.approx(mutant), "fixture has no error smaller than half a pen step"

    def test_rounding_the_difference_instead_of_each_dose(self) -> None:
        # round(|a-b|) is not |round(a)-round(b)|, and the second is what a pen actually delivers.
        #
        # This needs its own fixture: on SPREAD the two agree, because they only diverge when the two
        # roundings move in OPPOSITE directions. 65 g -> 5.42 U rounds down to 5, 79 g -> 6.58 U
        # rounds up to 7, so the pen delivers a 2 U difference where the carb gap is only 1.17 U.
        # A fixture without that shape cannot catch this bug, which is the thing worth knowing.
        fixture = [meal(65, 79)]
        real = dose_error(fixture, icr_g_per_u=12, increment_u=1.0).mean_u
        mutant = sum(
            round_to_increment(abs(m.predicted_carbs_g - m.true_carbs_g) / 12, 1.0)
            for m in fixture
        ) / len(fixture)
        assert real == pytest.approx(2.0)
        assert mutant == pytest.approx(1.0)
        assert real != pytest.approx(mutant)

    def test_multiplying_by_the_ratio_instead_of_dividing(self) -> None:
        real = dose_error(self.SPREAD, icr_g_per_u=12, increment_u=0.5).mean_u
        mutant = sum(
            abs(
                round_to_increment(m.predicted_carbs_g * 12, 0.5)
                - round_to_increment(m.true_carbs_g * 12, 0.5)
            )
            for m in self.SPREAD
        ) / len(self.SPREAD)
        assert real != pytest.approx(mutant)

    def test_thresholds_using_at_least_instead_of_greater_than(self) -> None:
        exact = [meal(0, 12), meal(0, 24)]  # exactly 1 U and 2 U at ICR 12
        real = dose_error(exact, icr_g_per_u=12, increment_u=0.5).share_above[1.0]
        errors = [
            abs(carbs_to_units(m.predicted_carbs_g, 12, 0.5) - carbs_to_units(m.true_carbs_g, 12, 0.5))
            for m in exact
        ]
        mutant = sum(1 for e in errors if e >= 1.0) / len(errors)
        assert real == pytest.approx(0.5)
        assert mutant == pytest.approx(1.0)
        assert real != pytest.approx(mutant)


class TestPercentileMutants:
    TAIL = [0.0] * 19 + [10.0]

    def test_p95_as_the_maximum_is_detectable(self) -> None:
        # Reporting max under the name P95 would overstate the tail. With n=20 nearest rank picks the
        # 19th value, so a single outlier in twenty is invisible to P95 and visible to max.
        assert percentile_nearest_rank(self.TAIL, 95) == pytest.approx(0.0)
        assert percentile_nearest_rank(self.TAIL, 95) != max(self.TAIL)
        # And they are not always distinguishable: with two outliers in twenty they coincide, so a
        # fixture with one bad meal is the only one that catches this mutant.
        two_outliers = [0.0] * 18 + [10.0, 10.0]
        assert percentile_nearest_rank(two_outliers, 95) == max(two_outliers)

    def test_p95_with_floor_instead_of_ceil_picks_a_lower_rank(self) -> None:
        values = [float(i) for i in range(1, 11)]
        real = percentile_nearest_rank(values, 95)
        ordered = sorted(values)
        mutant = ordered[max(1, math.floor(95 / 100 * len(ordered))) - 1]
        assert real != pytest.approx(mutant)

    def test_p95_as_the_mean_is_detectable(self) -> None:
        real = percentile_nearest_rank(self.TAIL, 95)
        mutant = sum(self.TAIL) / len(self.TAIL)
        assert real != pytest.approx(mutant)


class TestValidatorMutants:
    """Plausible bugs in the ground-truth validator (cv_eval/validate_ground_truth.py).

    The validator's job is to be exhaustive and to get line numbers and exit codes right. Each mutant
    below is the version a tired person would write; each is asserted to produce a different answer on
    a fixture, which is what proves the fixtures discriminate.
    """

    FOUR_FAULTS = [
        validate_row(meal_id="M1", grams_as_served="-5", plate_total_g=""),
        validate_row(meal_id="M2", dish_id="not_a_dish", photo_filename="M2.jpg", plate_total_g=""),
        validate_row(meal_id="M3", composition_source="", photo_filename="M3.jpg", plate_total_g=""),
        validate_row(meal_id="M4", carbs_per_100g="140", photo_filename="M4.jpg", plate_total_g=""),
    ]

    def _report(self, rows, **kwargs):
        return validate_ground_truth(
            csv_file(rows), known_dish_ids={"khobz", "harira"}, **kwargs
        )

    def test_stopping_at_the_first_problem_loses_the_rest(self) -> None:
        # The loader's behaviour, which is correct THERE and wrong here. This is the mutant that
        # matters most: a validator reporting one problem per run is barely better than no validator.
        real = self._report(self.FOUR_FAULTS).errors
        mutant = real[:1]
        assert len(real) == 4
        assert len(mutant) != len(real)

    def test_counting_data_rows_instead_of_file_lines_shifts_every_number(self) -> None:
        # Forgetting the header is line 1 points the collector at the wrong row of their spreadsheet.
        (problem,) = self._report(
            [
                validate_row(meal_id="M1", plate_total_g=""),
                validate_row(meal_id="M2", photo_filename="M2.jpg", grams_as_served="0", plate_total_g=""),
            ]
        ).errors
        mutant_line = problem.lines[0] - 1
        assert problem.lines[0] == 3
        assert mutant_line != problem.lines[0]

    def test_an_absolute_only_tolerance_rejects_a_large_dish_that_is_fine(self) -> None:
        # 1 kg of components, 18 g apart: inside 2% and far outside a flat 5 g.
        rows = [
            validate_row(meal_id="M1", component_name="a", grams_as_served="500", carbs_per_100g="5", plate_total_g="1018"),
            validate_row(meal_id="M1", component_name="b", grams_as_served="500", carbs_per_100g="5", plate_total_g="1018"),
        ]
        real = [p.code for p in self._report(rows).errors]
        mutant = [p.code for p in self._report(rows, tolerance_fraction=0.0).errors]
        assert real == []
        assert mutant == ["PLATE_TOTAL_MISMATCH"]

    def test_an_exclusive_tolerance_rejects_a_difference_exactly_at_the_allowance(self) -> None:
        # abs(diff) > allowed versus >= allowed. 150 g of components, 5 g apart, flat allowance 5 g.
        rows = [
            validate_row(meal_id="M1", component_name="a", grams_as_served="100", carbs_per_100g="5", plate_total_g="155"),
            validate_row(meal_id="M1", component_name="b", grams_as_served="50", carbs_per_100g="5", plate_total_g="155"),
        ]
        assert [p.code for p in self._report(rows).errors] == []
        # The mutant is reproduced by shrinking the allowance below the difference, which is exactly
        # what >= would do at the boundary.
        assert [
            p.code for p in self._report(rows, tolerance_g=4.999).errors
        ] == ["PLATE_TOTAL_MISMATCH"]

    def test_keying_photo_uniqueness_on_the_meal_too_finds_nothing(self) -> None:
        rows = [
            validate_row(meal_id="M1", photo_filename="shared.jpg"),
            validate_row(meal_id="M2", photo_filename="shared.jpg"),
        ]
        real = [p.code for p in self._report(rows).errors]
        mutant_keys = {(r["meal_id"], r["photo_filename"]) for r in rows}
        assert real == ["PHOTO_SHARED_BY_MEALS"]
        assert len(mutant_keys) == len(rows), "keyed on the pair, nothing looks duplicated"

    def test_keying_photo_uniqueness_on_the_filename_alone_flags_a_legitimate_meal(self) -> None:
        # The opposite error, and the reason the rule is "one filename to one meal_id" rather than
        # "one filename per row": every component row of one meal shares its photo.
        rows = [
            validate_row(meal_id="M1", component_name="potato", grams_as_served="180", plate_total_g="270"),
            validate_row(meal_id="M1", component_name="carrot", grams_as_served="90", plate_total_g="270"),
        ]
        real = [p.code for p in self._report(rows).errors]
        filenames = [r["photo_filename"] for r in rows]
        mutant_duplicates = len(filenames) - len(set(filenames))
        assert real == []
        assert mutant_duplicates == 1, "a per-row check would call this a duplicate"

    def test_an_exit_code_counting_warnings_blocks_a_usable_file(self) -> None:
        report = self._report([validate_row(meal_id="M1", plate_total_g="")])
        assert report.warnings and not report.errors
        assert report.ok is True
        mutant_ok = not report.problems  # counts warnings too
        assert mutant_ok is False
        assert mutant_ok != report.ok

    def test_an_exit_code_ignoring_errors_passes_a_broken_file(self) -> None:
        # The fixture has to be warning-FREE for this mutant to be visible: on a file carrying both,
        # "look at the wrong list" reaches the same verdict by luck and the mutant hides. Worth
        # recording, because it is the same trap that made FOUR_FAULTS useless here.
        report = self._report([validate_row(meal_id="M1", dish_id="not_a_dish")])
        assert [p.code for p in report.errors] == ["DISH_NOT_IN_LIST"]
        assert report.warnings == ()
        assert report.ok is False
        mutant_ok = not report.warnings  # looked at the wrong list
        assert mutant_ok is True
        assert mutant_ok != report.ok

    def test_an_exclusive_carb_bound_rejects_pure_sugar(self) -> None:
        # 0 <= x <= 100 versus 0 <= x < 100. Sugar is exactly 100 and is not a typo.
        real = [p.code for p in self._report([validate_row(meal_id="M1", carbs_per_100g="100")]).errors]
        assert real == []
        mutant_rejects = not 0 <= 100.0 < 100
        assert mutant_rejects is True

    def test_an_inclusive_plausibility_band_warns_at_a_value_that_is_fine(self) -> None:
        # > PLATE_MAX_PLAUSIBLE_G versus >=. A plate of exactly 1500 g is the threshold, not past it.
        rows = [
            validate_row(meal_id="M1", component_name="a", grams_as_served="900", carbs_per_100g="5", plate_total_g="1500"),
            validate_row(meal_id="M1", component_name="b", grams_as_served="600", carbs_per_100g="5", plate_total_g="1500"),
        ]
        codes = [p.code for p in self._report(rows).problems]
        assert "PLATE_IMPLAUSIBLY_HEAVY" not in codes
        assert 1500.0 >= PLATE_MAX_PLAUSIBLE_G, "the mutant would warn here"
