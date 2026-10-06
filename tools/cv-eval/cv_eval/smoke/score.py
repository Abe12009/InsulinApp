"""Score a smoke run, and refuse to draw a conclusion a handful of meals cannot support.

Three things happen here, in this order, and the order is the point:

1. **The ground truth is validated first** and scoring is refused if it has errors. Scoring against a
   file already known to be internally inconsistent produces numbers that look exactly like findings.
2. **The reliability rates come before the accuracy metrics**, because they are the ones a smoke run
   can actually answer. If a real model fails contract validation half the time, the MAE is irrelevant.
3. **The accuracy metrics are the EXISTING ones** - `evaluate` and `render` from `cv_eval.report`,
   unchanged. No metric is reimplemented here: MAE, signed bias, MAPE, coverage with width, the dose
   sweep after pen rounding and the per-dish register all come from code that was already tested.

## The verdict gate

The per-dish register already withholds a figure below `MIN_SAMPLES_PER_DISH`, and P95 below
`MIN_SAMPLES_FOR_TAIL_CLAIM`. The overall figures had no such gate, so this adds one: below the
threshold the report opens with INSUFFICIENT DATA and the numbers beneath are labelled diagnostics
rather than findings.

They are still printed. A smoke test's job is to show whether the pipeline produces sane numbers at
all, and a blank page cannot do that. The gate stops them being read as a result, not as a signal.

`MIN_SAMPLES_PER_DISH` is reused as that threshold rather than inventing a fourth placeholder, and the
reuse is flagged as an assumption because it is arguably wrong in an interesting direction: 20 samples
of one dish supports more than 20 spread across twelve dishes, so if anything the overall gate should
be higher. A statistician should set it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..coverage import MIN_SAMPLES_PER_DISH
from ..groundtruth import GroundTruthError, load_dish_ids, load_ground_truth, load_predictions
from ..intervals import CONFIDENCE_LEVEL, clopper_pearson
from ..metrics import MIN_SAMPLES_FOR_TAIL_CLAIM, percentile_nearest_rank
from ..report import DEFAULT_DISHES, evaluate, render
from ..validate_ground_truth import StructuralError, validate_ground_truth
from .record import Outcome, RunRecord, read_run_log

#: Meals needed before the OVERALL accuracy figures are presented as anything but diagnostics.
#: Reused from the per-dish rule rather than invented - see the module docstring. PLACEHOLDER.
MIN_MEALS_FOR_ACCURACY_CLAIM = MIN_SAMPLES_PER_DISH


def _rate_line(label: str, events: int, trials: int) -> str:
    """A rate with an exact binomial interval.

    Exact rather than bootstrap because a smoke run's whole problem is small n, and a count of zero
    must still bound the rate: 0 of 8 is "below 36.9 %", not "0 %". A bootstrap cannot say that - it
    has no event to resample - which is why `intervals.clopper_pearson` exists.
    """
    if trials == 0:
        return f"| {label} | - | no photographs |"
    interval = clopper_pearson(events, trials).scaled(100)
    share = events / trials * 100
    return (
        f"| {label} | {events}/{trials} = {share:.1f} % | "
        f"{CONFIDENCE_LEVEL * 100:g} % CI {interval.low:.1f} – {interval.high:.1f} % |"
    )


def reliability_section(records: list[RunRecord]) -> list[str]:
    total = len(records)
    counts = {outcome: 0 for outcome in Outcome}
    for record in records:
        counts[record.outcome] += 1

    estimates = counts[Outcome.ESTIMATE]
    abstentions = counts[Outcome.LOW_CONFIDENCE] + counts[Outcome.UNRECOGNIZED]
    failures = sum(counts[o] for o in Outcome if o.is_failure)

    out = [
        "## Did the flow work?",
        "",
        "**These are the numbers a smoke run can actually answer**, and they decide whether the",
        "feature is viable at all. Rates carry exact binomial intervals because a count of zero from",
        "a handful of photographs is not evidence of nothing going wrong - it is an upper bound.",
        "",
        "| rate | observed | interval |",
        "|---|---|---|",
        _rate_line("usable estimate", estimates, total),
        _rate_line("**contract validation failed**", counts[Outcome.CONTRACT_FAILED], total),
        _rate_line("**timed out**", counts[Outcome.TIMEOUT], total),
        _rate_line("HTTP error from our server", counts[Outcome.HTTP_ERROR], total),
        _rate_line("transport error", counts[Outcome.TRANSPORT_ERROR], total),
        _rate_line("photograph unreadable", counts[Outcome.PHOTO_UNREADABLE], total),
        _rate_line("model declined (not a failure)", abstentions, total),
        "",
        f"Any failure at all: {failures}/{total}. **A declined estimate is not counted as a failure** -",
        "an honest refusal routes the user to manual entry, which is the system working as designed.",
        "",
    ]

    latencies = sorted(r.latency_ms for r in records if r.outcome is not Outcome.PHOTO_UNREADABLE)
    if latencies:
        p95 = (
            f"{percentile_nearest_rank(latencies, 95):.0f} ms"
            if len(latencies) >= MIN_SAMPLES_FOR_TAIL_CLAIM
            else f"not reliable at this n (n={len(latencies)}, need {MIN_SAMPLES_FOR_TAIL_CLAIM})"
        )
        out += [
            "### Latency",
            "",
            "| | |",
            "|---|---|",
            f"| fastest | {latencies[0]:.0f} ms |",
            f"| median | {percentile_nearest_rank(latencies, 50):.0f} ms |",
            f"| P95 | {p95} |",
            f"| slowest | {latencies[-1]:.0f} ms |",
            "",
            "P95 obeys the same tail gate as every other P95 in this harness. Slowest is not gated:",
            "it is the worst wait actually observed, a fact rather than an estimate.",
            "",
        ]

    details: dict[str, int] = {}
    for record in records:
        if record.failure_detail:
            details[record.failure_detail] = details.get(record.failure_detail, 0) + 1
    if details:
        out += ["### Why validation failed", "", "| count | detail |", "|---|---|"]
        out += [f"| {count} | {detail} |" for detail, count in sorted(details.items(), key=lambda kv: -kv[1])]
        out += [
            "",
            "This is the actionable half: which check rejected the body, not merely that one did.",
            "",
        ]
    return out


def verdict_section(scored: int, total_photos: int) -> list[str]:
    enough = scored >= MIN_MEALS_FOR_ACCURACY_CLAIM
    headline = (
        "## Verdict: measurements below are DIAGNOSTICS, not findings"
        if not enough
        else "## Verdict: the sample clears the minimum for an overall figure"
    )
    body = (
        [
            f"**INSUFFICIENT DATA for any accuracy conclusion.** {scored} meal(s) were scored; the",
            f"minimum for an overall figure in this harness is {MIN_MEALS_FOR_ACCURACY_CLAIM}.",
            "",
            "The accuracy numbers are printed anyway, because the point of a smoke run is to see",
            "whether the pipeline produces sane numbers at all and a blank page cannot show that.",
            "Read them as a signal that the wiring works, never as a measure of how well it works.",
            "",
            f"Per-dish figures and P95 are withheld by the existing rules ({MIN_SAMPLES_PER_DISH} and",
            f"{MIN_SAMPLES_FOR_TAIL_CLAIM} samples); this verdict extends the same caution to the totals.",
        ]
        if not enough
        else [
            f"{scored} meals scored, at or above the {MIN_MEALS_FOR_ACCURACY_CLAIM}-meal minimum.",
            "",
            "That threshold is a PLACEHOLDER reused from the per-dish rule and is not a statistical",
            "claim. It is arguably too low for a total spread across several dishes. Clearing it means",
            "the figures are no longer suppressed, not that they are conclusive.",
        ]
    )
    return [headline, "", *body, "", f"Photographs attempted: {total_photos}.", ""]


def build_report(ground_truth: Path, run_dir: Path, dishes: Path | None) -> tuple[str, int]:
    """Returns `(markdown, exit_code)`. Exit code 1 when the ground truth is unusable."""
    dish_path = dishes if dishes is not None else DEFAULT_DISHES
    dish_ids = load_dish_ids(dish_path) if dish_path.exists() else None

    lines = [
        "# Smoke evaluation report",
        "",
        "> PROTOTYPE. Your own test meals only. This answers whether the photo flow WORKS, not how",
        "> accurate it is - see the verdict below.",
        "",
    ]

    # 1. The ground truth must be sound before anything is scored against it.
    try:
        validation = validate_ground_truth(ground_truth, known_dish_ids=dish_ids)
    except StructuralError as exc:
        return "\n".join([*lines, f"**Ground truth unusable:** {exc}", ""]), 1

    if validation.errors:
        lines += [
            "## Refusing to score",
            "",
            f"The ground-truth file has {len(validation.errors)} error(s). Scoring a file already known",
            "to be inconsistent produces numbers that look exactly like findings, so this stops here.",
            "",
            "```",
            validation.render().rstrip(),
            "```",
            "",
        ]
        return "\n".join(lines), 1

    if validation.warnings:
        lines += [
            f"Ground truth passed with {len(validation.warnings)} warning(s); they do not block scoring.",
            "",
        ]

    records = read_run_log(run_dir / "run-log.csv")
    meals = load_ground_truth(ground_truth, known_dish_ids=dish_ids)
    predictions = load_predictions(run_dir / "predictions.csv")
    evaluation = evaluate(meals, predictions)

    lines += verdict_section(len(evaluation.scored), len(records))
    lines += reliability_section(records)
    lines += [
        "---",
        "",
        "## Accuracy diagnostics",
        "",
        "Everything below is produced by the existing scorer (`cv_eval.report`) with no changes, so",
        "every metric is one that was already tested: MAE, signed bias, MAPE, interval coverage with",
        "width, the dose-error sweep after pen rounding, and the per-dish register.",
        "",
        render(evaluation, known_dish_ids=sorted(dish_ids) if dish_ids else None),
    ]
    return "\n".join(lines), 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cv_eval.smoke.score",
        description=(
            "Score a smoke run against weighed ground truth, and report the validation-failure and "
            "timeout rates that decide whether the flow works at all."
        ),
    )
    parser.add_argument("--ground-truth", required=True, type=Path)
    parser.add_argument("--run-dir", required=True, type=Path, help="the --out-dir of a smoke run")
    parser.add_argument("--dishes", type=Path, help="controlled dish list (default: the bundled one)")
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    args = parser.parse_args(argv)

    try:
        report, code = build_report(args.ground_truth, args.run_dir, args.dishes)
    except (GroundTruthError, OSError, ValueError) as exc:
        print(f"cannot score: {exc}", file=sys.stderr)
        return 1

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(report)
    return code


if __name__ == "__main__":
    sys.exit(main())
