"""Per-dish coverage register.

An aggregate error figure over a dataset whose dish mix does not match how people actually eat tells
you nothing useful. This register exists so that "40 khobz samples, MAE 12 g" and "2 rfissa samples,
error unknown" cannot be averaged into one reassuring number.

The rule enforced here: **below the minimum sample size, no error figure is produced at all** - not a
number with a caveat, not a number in parentheses. A reader skims numbers and ignores caveats.
"""

from __future__ import annotations

from dataclasses import dataclass

from .metrics import ScoredMeal, carb_error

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
class DishCoverage:
    dish_id: str
    n: int
    #: None when n < MIN_SAMPLES_PER_DISH. Deliberately not a number below the threshold.
    mae_g: float | None
    bias_g: float | None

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


def dish_register(
    meals: list[ScoredMeal],
    known_dish_ids: list[str] | None = None,
    minimum: int = MIN_SAMPLES_PER_DISH,
) -> list[DishCoverage]:
    """Counts per dish, and an error figure only where there is enough data to justify one.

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
        if len(dish_meals) >= minimum:
            stats = carb_error(dish_meals)
            register.append(
                DishCoverage(dish_id=dish_id, n=len(dish_meals), mae_g=stats.mae_g, bias_g=stats.bias_g)
            )
        else:
            register.append(DishCoverage(dish_id=dish_id, n=len(dish_meals), mae_g=None, bias_g=None))
    return register


def coverage_summary(register: list[DishCoverage]) -> tuple[int, int]:
    """(dishes with enough data, dishes total) - the headline a reviewer should see first."""
    return sum(1 for d in register if d.sufficient), len(register)
