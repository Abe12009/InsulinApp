"""Per-dish register, CSV validation, and the end-to-end report. Synthetic data only."""

from __future__ import annotations

from pathlib import Path

import pytest

from cv_eval.coverage import (
    INSUFFICIENT_DATA,
    MIN_SAMPLES_PER_DISH,
    coverage_summary,
    dish_register,
)
from cv_eval.groundtruth import (
    GroundTruthError,
    load_dish_ids,
    load_ground_truth,
    load_predictions,
)
from cv_eval.metrics import (
    MIN_SAMPLES_FOR_TAIL_CLAIM,
    TAIL_NOT_RELIABLE,
    AbstentionMetrics,
    ScoredMeal,
)
from cv_eval.predictors import MealContext, Predictor, run_predictor
from cv_eval.groundtruth import Prediction
from cv_eval.report import Evaluation, evaluate, main, render

from .synthetic import csv_file as _csv
from .synthetic import row as _row

DATA = Path(__file__).resolve().parent.parent / "data"


def meal(dish_id: str, true_g: float = 60, pred_g: float = 70, index: int = 0) -> ScoredMeal:
    return ScoredMeal(
        meal_id=f"{dish_id}-{index}",
        dish_id=dish_id,
        true_carbs_g=true_g,
        predicted_carbs_g=pred_g,
        interval_low_g=pred_g - 10,
        interval_high_g=pred_g + 10,
    )


# --------------------------------------------------------------------------------------
# Per-dish register
# --------------------------------------------------------------------------------------


class TestDishRegister:
    def test_a_dish_below_the_minimum_reports_no_number_at_all(self) -> None:
        register = dish_register([meal("rfissa", index=i) for i in range(3)], minimum=20)
        row = next(d for d in register if d.dish_id == "rfissa")
        assert row.n == 3
        assert row.mae_g is None
        assert row.bias_g is None
        assert row.describe_mae(20) == f"{INSUFFICIENT_DATA} (n=3, need 20)"
        # The point: no digit that could be mistaken for an error figure.
        assert "g" not in row.describe_mae(20).replace("insufficient data", "")

    def test_a_dish_at_the_minimum_reports_a_figure(self) -> None:
        register = dish_register([meal("khobz", index=i) for i in range(20)], minimum=20)
        row = next(d for d in register if d.dish_id == "khobz")
        assert row.n == 20
        assert row.mae_g == pytest.approx(10)
        assert row.describe_mae(20) == "10.0 g"

    def test_one_sample_short_of_the_minimum_still_reports_nothing(self) -> None:
        register = dish_register([meal("khobz", index=i) for i in range(19)], minimum=20)
        assert next(d for d in register if d.dish_id == "khobz").mae_g is None

    def test_a_well_covered_dish_does_not_rescue_a_poorly_covered_one(self) -> None:
        # The reason the register exists: an aggregate would average these into one number.
        meals = [meal("khobz", 60, 70, i) for i in range(20)] + [meal("rfissa", 100, 10, 0)]
        register = dish_register(meals, minimum=20)
        by_dish = {d.dish_id: d for d in register}
        assert by_dish["khobz"].mae_g == pytest.approx(10)
        assert by_dish["rfissa"].mae_g is None

    def test_dishes_with_zero_samples_are_listed_rather_than_omitted(self) -> None:
        register = dish_register([meal("khobz")], known_dish_ids=["khobz", "harira", "tangia"])
        assert {d.dish_id for d in register} == {"khobz", "harira", "tangia"}
        assert next(d for d in register if d.dish_id == "harira").n == 0

    def test_the_summary_counts_sufficiently_covered_dishes(self) -> None:
        meals = [meal("khobz", index=i) for i in range(20)] + [meal("harira", index=0)]
        assert coverage_summary(dish_register(meals, minimum=20)) == (1, 2)


# --------------------------------------------------------------------------------------
# Ground truth loading
# --------------------------------------------------------------------------------------


class TestGroundTruth:
    def test_the_bundled_example_loads_and_sums_components(self) -> None:
        dish_ids = load_dish_ids(DATA / "dishes.csv")
        meals = load_ground_truth(DATA / "ground_truth.example.csv", known_dish_ids=dish_ids)
        by_id = {m.meal_id: m for m in meals}
        # khobz: 120 g at 52 g/100 g
        assert by_id["SYNTH-001"].true_carbs_g == pytest.approx(62.4)
        # tagine: potato 180*0.17 + carrot 90*0.096 + oil 0 = 30.6 + 8.64
        assert by_id["SYNTH-002"].true_carbs_g == pytest.approx(39.24)
        assert len(by_id["SYNTH-002"].components) == 3

    def test_oil_is_present_as_a_component_even_at_zero_carbs(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        tagine = next(m for m in meals if m.meal_id == "SYNTH-002")
        assert any(c.component_name == "olive oil" for c in tagine.components)

    def test_portion_fraction_scales_a_shared_dish(self) -> None:
        rows = _csv(
            [
                _row(
                    meal_id="M1",
                    grams_as_served="200",
                    carbs_per_100g="25",
                    portion_fraction="0.5",
                    plate_total_g="200",
                ),
            ]
        )
        meals = load_ground_truth(rows)
        assert meals[0].true_carbs_g == pytest.approx(25.0)  # 200 * 25% * 0.5

    @pytest.mark.parametrize(
        ("override", "fragment"),
        [
            ({"dish_id": "not_a_dish"}, "not in the controlled list"),
            ({"grams_as_served": "0"}, "must be > 0"),
            ({"grams_as_served": "-5"}, "must be > 0"),
            ({"grams_as_served": "abc"}, "is not a number"),
            ({"carbs_per_100g": "140"}, "must be 0-100"),
            ({"carbs_per_100g": "-1"}, "must be 0-100"),
            ({"composition_source": ""}, "no provenance"),
            ({"photo_filename": ""}, "photo_filename is blank"),
            ({"plate_state": "eaten"}, "plate_state must be one of"),
            ({"photo_quality": "lovely"}, "photo_quality must be one of"),
            ({"portion_fraction": "1.5"}, "portion_fraction must be in"),
            ({"meal_id": ""}, "meal_id is blank"),
        ],
    )
    def test_a_bad_row_is_refused_with_a_specific_reason(
        self, override: dict[str, str], fragment: str
    ) -> None:
        rows = _csv([_row(**override)])
        with pytest.raises(GroundTruthError, match=fragment):
            load_ground_truth(rows, known_dish_ids={"khobz"})

    def test_a_meal_with_conflicting_dish_ids_is_refused(self) -> None:
        rows = _csv(
            [
                _row(meal_id="M1", dish_id="khobz"),
                _row(meal_id="M1", dish_id="harira"),
            ]
        )
        with pytest.raises(GroundTruthError, match="conflicting dish_ids"):
            load_ground_truth(rows, known_dish_ids={"khobz", "harira"})

    def test_a_missing_column_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.csv"
        path.write_text("meal_id,dish_id\nM1,khobz\n", encoding="utf-8")
        with pytest.raises(GroundTruthError, match="missing columns"):
            load_ground_truth(path)

    def test_an_empty_file_is_refused(self, tmp_path: Path) -> None:
        from cv_eval.groundtruth import GROUND_TRUTH_COLUMNS

        path = tmp_path / "empty.csv"
        path.write_text(",".join(GROUND_TRUTH_COLUMNS) + "\n", encoding="utf-8")
        with pytest.raises(GroundTruthError, match="no data rows"):
            load_ground_truth(path)


class TestPredictionLoading:
    def test_the_bundled_example_loads(self) -> None:
        predictions = load_predictions(DATA / "predictions.example.csv")
        assert len(predictions) == 6
        kinds = {p.meal_id: p.kind for p in predictions}
        assert kinds["SYNTH-003"] == "UNRECOGNIZED"
        assert kinds["SYNTH-004"] == "LOW_CONFIDENCE"

    def test_a_non_estimate_carries_no_number(self) -> None:
        predictions = load_predictions(DATA / "predictions.example.csv")
        abstained = next(p for p in predictions if p.kind == "UNRECOGNIZED")
        assert abstained.central_g is None
        assert abstained.low_g is None
        assert abstained.high_g is None

    def test_an_abstention_without_a_reason_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "p.csv"
        path.write_text(
            "meal_id,kind,central_g,low_g,high_g,confidence,reason,predictor_name,predictor_version\n"
            "M1,UNRECOGNIZED,,,,,,p,v0\n",
            encoding="utf-8",
        )
        with pytest.raises(GroundTruthError, match="needs a reason"):
            load_predictions(path)

    @pytest.mark.parametrize(
        ("central", "low", "high", "fragment"),
        [
            ("50", "60", "70", "low <= central <= high"),
            ("50", "10", "40", "low <= central <= high"),
            ("50", "-5", "70", "low_g must be >= 0"),
        ],
    )
    def test_an_incoherent_interval_is_refused(
        self, tmp_path: Path, central: str, low: str, high: str, fragment: str
    ) -> None:
        path = tmp_path / "p.csv"
        path.write_text(
            "meal_id,kind,central_g,low_g,high_g,confidence,reason,predictor_name,predictor_version\n"
            f"M1,ESTIMATE,{central},{low},{high},0.5,,p,v0\n",
            encoding="utf-8",
        )
        with pytest.raises(GroundTruthError, match=fragment):
            load_predictions(path)

    def test_an_unknown_kind_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "p.csv"
        path.write_text(
            "meal_id,kind,central_g,low_g,high_g,confidence,reason,predictor_name,predictor_version\n"
            "M1,PROBABLY_FINE,50,40,60,0.5,,p,v0\n",
            encoding="utf-8",
        )
        with pytest.raises(GroundTruthError, match="kind must be one of"):
            load_predictions(path)


# --------------------------------------------------------------------------------------
# Predictor interface and abstention accounting
# --------------------------------------------------------------------------------------


class _AlwaysAbstains:
    """A SYNTHETIC predictor for testing the harness. Not a model and not a baseline."""

    name = "always-abstains"
    version = "v0"

    def predict(self, meal: MealContext) -> Prediction:
        return Prediction(
            meal_id=meal.meal_id,
            kind="LOW_CONFIDENCE",
            central_g=None,
            low_g=None,
            high_g=None,
            confidence=None,
            reason="CONFIDENCE_BELOW_THRESHOLD",
            predictor_name=self.name,
            predictor_version=self.version,
        )


class _CheatsIfItCan:
    """Used only to assert the context withholds ground truth."""

    name = "cheater"
    version = "v0"

    def predict(self, meal: MealContext) -> Prediction:
        assert not hasattr(meal, "true_carbs_g")
        assert not hasattr(meal, "components")
        return Prediction(
            meal_id=meal.meal_id,
            kind="ESTIMATE",
            central_g=50.0,
            low_g=40.0,
            high_g=60.0,
            confidence=0.5,
            reason="",
            predictor_name=self.name,
            predictor_version=self.version,
        )


class TestPredictorInterface:
    def test_the_protocol_is_satisfied_by_a_plain_class(self) -> None:
        assert isinstance(_AlwaysAbstains(), Predictor)

    def test_the_context_does_not_expose_ground_truth(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        run_predictor(_CheatsIfItCan(), meals)  # assertions are inside predict()

    def test_abstentions_are_counted_and_never_scored(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        evaluation = evaluate(meals, run_predictor(_AlwaysAbstains(), meals))
        assert evaluation.scored == []
        assert evaluation.abstention.rate == 1.0
        assert evaluation.abstention.abstained == len(meals)

    def test_abstaining_on_everything_produces_no_metrics_rather_than_a_perfect_score(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        evaluation = evaluate(meals, run_predictor(_AlwaysAbstains(), meals))
        report = render(evaluation)
        assert "No meals were estimated" in report
        assert "100.0 %" in report  # the abstention rate is stated plainly

    def test_a_missing_prediction_counts_as_an_abstention(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        evaluation = evaluate(meals, [])
        assert evaluation.abstention.abstained_by_reason == {"NO_PREDICTION": len(meals)}

    def test_a_prediction_for_an_unknown_meal_is_refused(self) -> None:
        meals = load_ground_truth(DATA / "ground_truth.example.csv")
        stray = Prediction(
            meal_id="NOT-A-MEAL",
            kind="ESTIMATE",
            central_g=10,
            low_g=5,
            high_g=15,
            confidence=0.5,
            reason="",
            predictor_name="p",
            predictor_version="v0",
        )
        with pytest.raises(ValueError, match="absent from ground truth"):
            evaluate(meals, [stray])


# --------------------------------------------------------------------------------------
# Report and CLI
# --------------------------------------------------------------------------------------


class TestReport:
    def _report(self) -> str:
        dish_ids = load_dish_ids(DATA / "dishes.csv")
        meals = load_ground_truth(DATA / "ground_truth.example.csv", known_dish_ids=dish_ids)
        predictions = load_predictions(DATA / "predictions.example.csv")
        return render(evaluate(meals, predictions), known_dish_ids=sorted(dish_ids))

    def test_it_never_claims_a_pass(self) -> None:
        report = self._report().lower()
        for forbidden in ("pass", "acceptable:", "meets the threshold", "approved"):
            assert forbidden not in report

    def test_the_acceptance_table_is_reproduced_empty(self) -> None:
        report = self._report()
        assert "## Acceptance thresholds" in report
        assert "_not set_" in report
        assert "set by" in report

    def test_the_minimum_sample_size_is_flagged_as_a_placeholder(self) -> None:
        assert "placeholder" in self._report()

    def test_insufficient_dishes_appear_as_words_not_numbers(self) -> None:
        # The example set has one meal per dish, so every dish must read as insufficient.
        assert INSUFFICIENT_DATA in self._report()

    def test_abstentions_are_visible_beside_the_metrics(self) -> None:
        report = self._report()
        assert "## Abstention" in report
        assert "UNRECOGNIZED" in report or "LOW_CONFIDENCE" in report

    def test_every_default_ratio_appears_in_the_dose_table(self) -> None:
        report = self._report()
        assert "## Dose error, after pen rounding" in report
        for icr in ("5", "8", "12", "15"):
            assert f"| {icr} |" in report

    def test_the_per_dish_dose_table_names_the_ratio_it_used(self) -> None:
        # These figures are ratio-specific, unlike the sweep, so the heading has to say which ratio.
        report = self._report()
        assert "### Dose error per dish, at ICR 12 g/U and a 0.5 U pen step" in report
        assert "placeholder" in report

    def test_the_report_explains_why_max_is_shown_beside_p95(self) -> None:
        report = self._report()
        assert "Max is not" in report
        assert "Max is never withheld" in report

    def test_the_interval_settings_are_stated_in_the_report(self) -> None:
        report = self._report()
        assert "Every interval below is at 95 %" in report
        assert "percentile bootstrap, 2000 resamples, seeded" in report
        assert "meal level" in report

    def test_the_report_says_which_method_produced_which_column(self) -> None:
        # Two CI methods sit in adjacent columns, so a reader must be able to tell them apart without
        # reading the source.
        report = self._report()
        assert "MAE 95 % CI (bootstrap)" in report
        assert "95 % CI (exact)" in report
        assert "Clopper-Pearson" in report

    def test_the_report_explains_why_the_shares_use_an_exact_interval(self) -> None:
        report = self._report()
        assert "cannot bound a count it never observed" in report
        assert "13.7 %" in report
        # And that the two methods err in opposite directions, which a reviewer needs to know.
        assert "opposite directions" in report
        assert "conservative" in report

    def test_the_cli_writes_a_report(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        out = tmp_path / "report.md"
        code = main(
            [
                "--ground-truth",
                str(DATA / "ground_truth.example.csv"),
                "--predictions",
                str(DATA / "predictions.example.csv"),
                "--out",
                str(out),
            ]
        )
        assert code == 0
        assert "# CV evaluation report" in out.read_text(encoding="utf-8")



class TestReportWithEnoughData:
    """The rendered report at sample sizes that actually clear the gates.

    The bundled example has one meal per dish, so every figure there is withheld. These fixtures are
    the other half: one dish past the point gate only, one past the tail gate too.
    """

    def _render(self, counts: dict[str, int], resamples: int = 150) -> str:
        scored = [
            ScoredMeal(
                meal_id=f"{dish}-{i}",
                dish_id=dish,
                true_carbs_g=60.0,
                # One catastrophic meal per dish, the rest small errors: the one-bad-meal case.
                predicted_carbs_g=180.0 if i == 0 else 60.0 + (i % 5) * 4,
                interval_low_g=40.0,
                interval_high_g=90.0,
            )
            for dish, count in counts.items()
            for i in range(count)
        ]
        evaluation = Evaluation(
            meals=[],
            predictions=[],
            scored=scored,
            abstention=AbstentionMetrics(total_meals=len(scored), scored=len(scored)),
        )
        # dish_register is called inside render with the default resample count; patching it down would
        # mean testing something other than what ships, so this runs the real 2000.
        return render(evaluation)

    def test_a_dish_past_the_point_gate_shows_mae_with_an_interval(self) -> None:
        report = self._render({"khobz": MIN_SAMPLES_PER_DISH})
        row = next(line for line in report.splitlines() if line.startswith("| khobz |"))
        assert "insufficient data" not in row
        assert "[" in row and "]" in row  # an interval, not a bare number

    def test_a_dish_past_the_point_gate_only_has_its_p95_withheld(self) -> None:
        report = self._render({"khobz": MIN_SAMPLES_PER_DISH})
        dose_row = [line for line in report.splitlines() if line.startswith("| khobz |")][-1]
        assert TAIL_NOT_RELIABLE in dose_row
        assert f"need {MIN_SAMPLES_FOR_TAIL_CLAIM}" in dose_row

    def test_the_bad_meal_is_visible_in_max_even_where_p95_is_withheld(self) -> None:
        # The whole point of printing both: 20 meals, one of them 120 g out, and the only figure that
        # shows it is max.
        report = self._render({"khobz": MIN_SAMPLES_PER_DISH})
        dose_row = [line for line in report.splitlines() if line.startswith("| khobz |")][-1]
        assert TAIL_NOT_RELIABLE in dose_row
        assert "10.00" in dose_row  # 120 g at ICR 12 is 10 U

    def test_a_dish_past_the_tail_gate_shows_a_p95_number(self) -> None:
        report = self._render({"khobz": MIN_SAMPLES_FOR_TAIL_CLAIM})
        dose_row = [line for line in report.splitlines() if line.startswith("| khobz |")][-1]
        assert TAIL_NOT_RELIABLE not in dose_row

    def test_two_renders_of_the_same_data_are_byte_identical(self) -> None:
        # Seeded bootstrap: a report that moved between runs could not be reviewed.
        counts = {"khobz": MIN_SAMPLES_PER_DISH}
        assert self._render(counts) == self._render(counts)

    def test_both_gates_appear_in_one_report_without_contradicting_each_other(self) -> None:
        report = self._render({"khobz": MIN_SAMPLES_FOR_TAIL_CLAIM, "harira": MIN_SAMPLES_PER_DISH})
        khobz = [line for line in report.splitlines() if line.startswith("| khobz |")][-1]
        harira = [line for line in report.splitlines() if line.startswith("| harira |")][-1]
        assert TAIL_NOT_RELIABLE not in khobz
        assert TAIL_NOT_RELIABLE in harira
