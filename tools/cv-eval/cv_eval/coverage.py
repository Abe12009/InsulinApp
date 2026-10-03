"""Per-dish coverage register.

An aggregate error figure over a dataset whose dish mix does not match how people actually eat tells
you nothing useful. This register exists so that "40 khobz samples, MAE 12 g" and "2 rfissa samples,
error unknown" cannot be averaged into one reassuring number.

Three rules enforced here, all of them about not overstating what a thin dataset supports:

1. **Below `MIN_SAMPLES_PER_DISH`, no error figure is produced at all** - not a number with a caveat,
   not a number in parentheses. A reader skims numbers and ignores caveats.
2. **Every point figure carries a bootstrap confidence interval.** A bare MAE prints identically at
   n=20 and n=200; the interval is the only thing on the page that distinguishes them.
3. **P95 is gated separately and higher** (`metrics.MIN_SAMPLES_FOR_TAIL_CLAIM`), because a claim about
   a tail needs more data than a claim about an average. Max is never gated: it is a fact, not an
   estimate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .bootstrap import (
    BOOTSTRAP_CONFIDENCE,
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    ConfidenceInterval,
    bootstrap_intervals,
)
from .metrics import (
    DOSE_ERROR_THRESHOLDS_U,
    MIN_SAMPLES_FOR_TAIL_CLAIM,
    REFERENCE_ICR_G_PER_U,
    REFERENCE_INCREMENT_U,
    ScoredMeal,
    carb_error,
    describe_p95,
    dose_error,
)

#: Minimum samples before a per-dish error figure is reported at all.
#:
#: PLACEHOLDER. 20 is a number chosen so this code can run; it is NOT a statistical or clinical
#: claim, and nobody qualified has set it. The right value depends on the within-dish variance of
#: home-cooked portions, which nobody has measured yet (docs/cv-plan.md: "what could not be
#: determined without data"), and on the error the clinician is willing to tolerate.
#:
#: Flagged for a clinician or statistician. Until it is set, every per-dish figure this harness
#: prints should be read as provisional.
MIN_SAMPLES_PER_DISH = 20

INSUFFICIENT_DATA = "insufficient data"


@dataclass(frozen=True)
class DishDoseError:
    """Dose error for one dish at ONE reference (ratio, increment) pair.

    Not a sweep: see `metrics.REFERENCE_ICR_G_PER_U` for why the per-dish view fixes a ratio, and note
    that every figure here is specific to it.
    """

    icr_g_per_u: float
    increment_u: float
    mean_u: float
    p95_u: float
    max_u: float
    share_above: dict[float, float]

    def describe_p95(self, n: int, minimum: int = MIN_SAMPLES_FOR_TAIL_CLAIM) -> str:
        return describe_p95(self.p95_u, n, minimum)


@dataclass(frozen=True)
class DishCoverage:
    dish_id: str
    n: int
    #: None when n < MIN_SAMPLES_PER_DISH. Deliberately not a number below the threshold.
    mae_g: float | None
    bias_g: float | None
    #: Present exactly when the point figures are. An interval attached to a number we refuse to print
    #: would be worse than either on its own.
    intervals: dict[str, ConfidenceInterval] | None = None
    dose: DishDoseError | None = None

    @property
    def sufficient(self) -> bool:
        return self.mae_g is not None

    def describe_mae(self, minimum: int = MIN_SAMPLES_PER_DISH) -> str:
        if self.mae_g is None:
            return f"{INSUFFICIENT_DATA} (n={self.n}, need {minimum})"
        return f"{self.mae_g:.1f} g"

    def describe_bias(self, minimum: int = MIN_SAMPLES_PER_DISH) -> str:
        if self.bias_g is None:
            return f"{INSUFFICIENT_DATA} (n={self.n}, need {minimum})"
        return f"{self.bias_g:+.1f} g"

    def describe_interval(self, name: str, unit: str = "", precision: int = 1) -> str:
        """The interval for one statistic, or a dash where there is no point figure to bound."""
        if self.intervals is None or name not in self.intervals:
            return "-"
        interval = self.intervals[name]
        if interval.degenerate:
            # [0, 0] on a share reads as certainty. It is the opposite: the bootstrap never saw the
            # event, so it cannot resample it, and the interval bounds nothing.
            return f"{interval.describe(unit, precision)} unbounded: the resamples never varied"
        return interval.describe(unit, precision)


def _share_above_percent(
    meals: Sequence[ScoredMeal], threshold: float, icr: float, increment: float
) -> float:
    """Share of meals above `threshold`, as a PERCENTAGE.

    Percent rather than a fraction on purpose: the report prints the point estimate as a percentage, so
    a fraction here would put the interval and the figure it bounds in different units. That bug is easy
    to write and easy to miss by eye - "2.2 % [0.0, 0.1]" looks like a tight interval rather than a
    mistake - so the statistic is stored in the unit it is reported in.
    """
    share = dose_error(list(meals), icr, increment, thresholds_u=(threshold,)).share_above[threshold]
    return share * 100


def dish_register(
    meals: list[ScoredMeal],
    known_dish_ids: list[str] | None = None,
    minimum: int = MIN_SAMPLES_PER_DISH,
    icr_g_per_u: float = REFERENCE_ICR_G_PER_U,
    increment_u: float = REFERENCE_INCREMENT_U,
    thresholds_u: tuple[float, ...] = DOSE_ERROR_THRESHOLDS_U,
    resamples: int = BOOTSTRAP_RESAMPLES,
    confidence: float = BOOTSTRAP_CONFIDENCE,
    base_seed: int = BOOTSTRAP_SEED,
) -> list[DishCoverage]:
    """Counts per dish, and error figures only where there is enough data to justify one.

    `known_dish_ids` lets the register list dishes with ZERO samples. A dish missing from the report
    entirely reads as "fine"; a dish listed with n=0 reads as "we have never tested this", which is
    the truth and the more useful thing to show.
    """
    by_dish: dict[str, list[ScoredMeal]] = {}
    for meal in meals:
        by_dish.setdefault(meal.dish_id, []).append(meal)

    for dish_id in known_dish_ids or []:
        by_dish.setdefault(dish_id, [])

    register: list[DishCoverage] = []
    for dish_id in sorted(by_dish):
        dish_meals = by_dish[dish_id]
        if len(dish_meals) < minimum:
            register.append(DishCoverage(dish_id=dish_id, n=len(dish_meals), mae_g=None, bias_g=None))
            continue

        stats = carb_error(dish_meals)
        dose = dose_error(dish_meals, icr_g_per_u, increment_u, thresholds_u=thresholds_u)

        # One set of resamples, every statistic evaluated on each. Four times cheaper than four
        # separate bootstraps, and the four intervals then describe the same resampling rather than
        # four unrelated ones.
        statistics = {
            "mae_g": lambda sample: carb_error(list(sample)).mae_g,
            "bias_g": lambda sample: carb_error(list(sample)).bias_g,
        }
        for threshold in thresholds_u:
            statistics[f"share_above_{threshold:g}"] = (
                lambda sample, t=threshold: _share_above_percent(sample, t, icr_g_per_u, increment_u)
            )

        register.append(
            DishCoverage(
                dish_id=dish_id,
                n=len(dish_meals),
                mae_g=stats.mae_g,
                bias_g=stats.bias_g,
                intervals=bootstrap_intervals(
                    dish_meals,
                    statistics,
                    seed_key=dish_id,
                    confidence=confidence,
                    resamples=resamples,
                    base_seed=base_seed,
                ),
                dose=DishDoseError(
                    icr_g_per_u=icr_g_per_u,
                    increment_u=increment_u,
                    mean_u=dose.mean_u,
                    p95_u=dose.p95_u,
                    max_u=dose.max_u,
                    share_above=dose.share_above,
                ),
            )
        )
    return register


def coverage_summary(register: list[DishCoverage]) -> tuple[int, int]:
    """(dishes with enough data, dishes total) - the headline a reviewer should see first."""
    return sum(1 for d in register if d.sufficient), len(register)
