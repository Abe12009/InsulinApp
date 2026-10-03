"""Assemble a Markdown report, and the CLI.

The report never says "pass" and never fills in a threshold. It presents measurements and reproduces
the acceptance table empty, with a "set by" column naming who owes each number. A harness that
declared success would be deciding something it has no standing to decide.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from .coverage import MIN_SAMPLES_PER_DISH, coverage_summary, dish_register
from .groundtruth import (
    GroundTruthMeal,
    Prediction,
    load_dish_ids,
    load_ground_truth,
    load_predictions,
)
from .metrics import (
    DEFAULT_ICRS,
    DEFAULT_INCREMENTS,
    AbstentionMetrics,
    ScoredMeal,
    carb_error,
    dose_error_sweep,
    interval_quality,
)

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DISHES = PACKAGE_ROOT / "data" / "dishes.csv"

#: Reproduced from docs/cv-plan.md section 3. Values are deliberately absent.
ACCEPTANCE_PARAMETERS = (
    ("Max acceptable carb MAE", "g", "clinician"),
    ("Max acceptable signed bias", "g", "clinician"),
    ("Min interval coverage", "%", "clinician"),
    ("Max acceptable interval width", "g", "clinician"),
    ("Max share of meals with dose error > 1 U", "%", "clinician"),
    ("Max share of meals with dose error > 2 U", "%", "clinician"),
    ("Max P95 dose error", "U", "clinician"),
    ("Min samples per dish", "count", "clinician + statistician"),
    ("Min user edit rate", "%", "usability + clinician"),
    ("Max added time-to-complete vs manual", "s", "usability"),
)


@dataclass(frozen=True)
class Evaluation:
    meals: list[GroundTruthMeal]
    predictions: list[Prediction]
    scored: list[ScoredMeal]
    abstention: AbstentionMetrics


def evaluate(meals: list[GroundTruthMeal], predictions: list[Prediction]) -> Evaluation:
    """Pair ground truth with predictions, separating estimates from abstentions."""
    by_meal = {p.meal_id: p for p in predictions}
    unknown = sorted(set(by_meal) - {m.meal_id for m in meals})
    if unknown:
        raise ValueError(f"predictions reference meal_ids absent from ground truth: {unknown}")

    scored: list[ScoredMeal] = []
    abstained: dict[str, int] = {}
    for meal in meals:
        prediction = by_meal.get(meal.meal_id)
        if prediction is None:
            # No prediction at all is an abstention, not a free pass.
            abstained["NO_PREDICTION"] = abstained.get("NO_PREDICTION", 0) + 1
            continue
        if not prediction.is_estimate:
            key = f"{prediction.kind}:{prediction.reason or 'unspecified'}"
            abstained[key] = abstained.get(key, 0) + 1
            continue
        assert prediction.central_g is not None  # guaranteed by load_predictions for ESTIMATE
        assert prediction.low_g is not None
        assert prediction.high_g is not None
        scored.append(
            ScoredMeal(
                meal_id=meal.meal_id,
                dish_id=meal.dish_id,
                true_carbs_g=meal.true_carbs_g,
                predicted_carbs_g=prediction.central_g,
                interval_low_g=prediction.low_g,
                interval_high_g=prediction.high_g,
            )
        )

    return Evaluation(
        meals=meals,
        predictions=predictions,
        scored=scored,
        abstention=AbstentionMetrics(
            total_meals=len(meals), scored=len(scored), abstained_by_reason=abstained
        ),
    )


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def render(
    evaluation: Evaluation,
    known_dish_ids: list[str] | None = None,
    icrs: tuple[float, ...] = DEFAULT_ICRS,
    increments: tuple[float, ...] = DEFAULT_INCREMENTS,
) -> str:
    predictor_names = sorted(
        {f"{p.predictor_name} {p.predictor_version}".strip() for p in evaluation.predictions}
    )
    out: list[str] = [
        "# CV evaluation report",
        "",
        "> Measurements only. This report does not decide whether anything is acceptable - see the",
        "> empty acceptance table at the end for who owes which number.",
        "",
        f"Predictor(s): {', '.join(predictor_names) or '(unnamed)'}",
        "",
        "## Abstention",
        "",
        "A declined estimate is counted here and excluded from every metric below. Scoring it as an",
        "error would punish honest refusal; omitting this section would let a predictor that abstains",
        "on everything look perfect.",
        "",
    ]
    out += _table(["", ""], [[k, v] for k, v in evaluation.abstention.as_rows()])

    if not evaluation.scored:
        out += [
            "",
            "## No meals were estimated",
            "",
            "Every meal was abstained on, so no error metric is computable. That is a reportable",
            "outcome, not an error in the harness.",
            "",
        ]
        return "\n".join(out) + "\n" + _acceptance_section()

    carbs = carb_error(evaluation.scored)
    intervals = interval_quality(evaluation.scored)

    out += ["", "## Carbohydrate error", ""]
    out += _table(["", ""], [[k, v] for k, v in carbs.as_rows()])
    out += [
        "",
        "Bias is signed: positive means the predictor overestimates carbohydrate, which overdoses.",
        "It is reported beside MAE because a bias shifts every dose the same way and accumulates",
        "across a day, where a symmetric error partly cancels.",
        "",
        "## Interval quality",
        "",
    ]
    out += _table(["", ""], [[k, v] for k, v in intervals.as_rows()])
    out += [
        "",
        "Coverage and width are reported together and cannot be obtained separately: an interval of",
        "0-400 g covers every meal and carries no information.",
        "",
        "## Dose error, after pen rounding",
        "",
        "Carbohydrate error expressed in pen-dialable units. Not a dose - only the food-bolus term,",
        "with no correction, insulin on board, cap or refusal gate. Swept across ratios because the",
        "same carb error is a different proposition at each: 40 g is 2.7 U at ICR 15 and 8 U at ICR 5.",
        "",
    ]
    sweep = dose_error_sweep(evaluation.scored, icrs=icrs, increments=increments)
    thresholds = sorted(sweep[0].share_above) if sweep else []
    out += _table(
        ["ICR (g/U)", "pen step (U)", "mean", "P95", "max"]
        + [f"share > {t:g} U" for t in thresholds],
        [
            [
                f"{d.icr_g_per_u:g}",
                f"{d.increment_u:g}",
                f"{d.mean_u:.2f}",
                f"{d.p95_u:.2f}",
                f"{d.max_u:.2f}",
            ]
            + [f"{d.share_above[t] * 100:.1f} %" for t in thresholds]
            for d in sweep
        ],
    )

    register = dish_register(evaluation.scored, known_dish_ids=known_dish_ids)
    sufficient, total = coverage_summary(register)
    out += [
        "",
        "## Per-dish coverage register",
        "",
        f"**{sufficient} of {total} dishes have at least {MIN_SAMPLES_PER_DISH} samples.**",
        "",
        f"`{MIN_SAMPLES_PER_DISH}` is a placeholder, not a statistical claim - see",
        "`cv_eval/coverage.py`. Below it no error figure is shown at all, because a number with a",
        "caveat gets read as a number.",
        "",
    ]
    out += _table(
        ["dish_id", "n", "MAE", "bias"],
        [[d.dish_id, str(d.n), d.describe_mae(), d.describe_bias()] for d in register],
    )
    return "\n".join(out) + "\n" + _acceptance_section()


def _acceptance_section() -> str:
    lines = [
        "",
        "## Acceptance thresholds",
        "",
        "Reproduced from docs/cv-plan.md section 3 and left empty on purpose. The harness measures;",
        "it does not decide. No row below has been filled by an engineer.",
        "",
    ]
    lines += _table(
        ["parameter", "unit", "value", "set by"],
        [[name, unit, "_not set_", who] for name, unit, who in ACCEPTANCE_PARAMETERS],
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cv_eval",
        description=(
            "Score carb predictions against weighed ground truth. Metrics only - no model, no "
            "dataset, no photos. See README.md."
        ),
    )
    parser.add_argument("--ground-truth", required=True, type=Path, help="component-level CSV")
    parser.add_argument("--predictions", required=True, type=Path, help="predictions CSV")
    parser.add_argument("--dishes", type=Path, default=DEFAULT_DISHES, help="controlled dish list")
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    parser.add_argument(
        "--icr",
        type=float,
        action="append",
        dest="icrs",
        help="carb ratio to sweep, repeatable (default 5, 8, 12, 15)",
    )
    args = parser.parse_args(argv)

    dish_ids = load_dish_ids(args.dishes) if args.dishes.exists() else None
    meals = load_ground_truth(args.ground_truth, known_dish_ids=dish_ids)
    predictions = load_predictions(args.predictions)
    evaluation = evaluate(meals, predictions)
    report = render(
        evaluation,
        known_dish_ids=sorted(dish_ids) if dish_ids else None,
        icrs=tuple(args.icrs) if args.icrs else DEFAULT_ICRS,
    )

    if args.out:
        args.out.write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
