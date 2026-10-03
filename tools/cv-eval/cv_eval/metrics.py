"""Carbohydrate and dose-error metrics, defined before any model exists.

Written this way round on purpose: a metric chosen after seeing a model's output is a metric chosen
to flatter it. See docs/cv-plan.md section 3.

Three decisions here are deliberate and easy to get wrong:

1. **Coverage and width are returned together.** An interval of 0-400 g covers every meal and tells
   you nothing. Reporting coverage without width is not a weaker report, it is a misleading one, so
   the two cannot be obtained separately.
2. **Signed bias is a first-class metric, not a footnote.** A model 15 g high on average shifts every
   dose the same direction and the error accumulates across a day rather than cancelling. A model
   with worse MAE and near-zero bias may well be the safer one.
3. **Abstention is counted, never scored.** A prediction of LOW_CONFIDENCE or UNRECOGNIZED is
   excluded from every metric - scoring it as a miss would punish honest refusal - but the abstention
   rate travels with the metrics, because a predictor that abstains on everything would otherwise
   score perfectly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .rounding import carbs_to_units

#: Carb ratios the dose-error table sweeps by default, in grams per unit.
DEFAULT_ICRS: tuple[float, ...] = (5.0, 8.0, 12.0, 15.0)

#: Pen increments swept by default.
DEFAULT_INCREMENTS: tuple[float, ...] = (0.5, 1.0)

#: Dose-error thresholds reported as shares, in units.
DOSE_ERROR_THRESHOLDS_U: tuple[float, ...] = (1.0, 2.0)

#: The single (ratio, increment) pair the PER-DISH dose table is computed at.
#:
#: PLACEHOLDER, both. The overall table sweeps every pair, but doing that per dish would be 27 dishes x
#: 8 pairs of rows that nobody reads, so the per-dish view needs one reference - and an engineer picked
#: it. A clinician should say which ratio the per-dish view ought to speak for, or that it should be a
#: different one per population. The report always names the pair in the table heading, so these figures
#: can never be mistaken for ratio-independent.
REFERENCE_ICR_G_PER_U = 12.0
REFERENCE_INCREMENT_U = 0.5

#: Samples required before a P95 is printed as a number at all.
#:
#: This is a SECOND and strictly higher gate than `coverage.MIN_SAMPLES_PER_DISH`, and the two do
#: different jobs: 20 asks "can we say anything about this dish", 40 asks "can we make a claim about its
#: TAIL". Nearest-rank P95 over 20 samples is the 19th value, so it cannot see a one-in-twenty event -
#: it would print a reassuring number precisely where it is blindest.
#:
#: PLACEHOLDER. 40 is an engineer's guess at "enough observations past the 95th percentile to mean
#: something". Flagged for a statistician.
MIN_SAMPLES_FOR_TAIL_CLAIM = 40

TAIL_NOT_RELIABLE = "not reliable at this n"


def describe_p95(
    value: float, n: int, minimum: int = MIN_SAMPLES_FOR_TAIL_CLAIM, precision: int = 2
) -> str:
    """A P95 figure, or a refusal to give one.

    Max is deliberately NOT gated this way. Max is "the worst thing we actually saw" - a fact, making no
    distributional claim - whereas P95 claims to locate a quantile of a distribution we have barely
    sampled. That asymmetry is why one bad meal in twenty shows up in max and is silent in P95.
    """
    if n < minimum:
        return f"{TAIL_NOT_RELIABLE} (n={n}, need {minimum})"
    return f"{value:.{precision}f}"


@dataclass(frozen=True)
class ScoredMeal:
    """One meal where the predictor committed to an estimate, paired with ground truth."""

    meal_id: str
    dish_id: str
    true_carbs_g: float
    predicted_carbs_g: float
    interval_low_g: float
    interval_high_g: float


def percentile_nearest_rank(values: list[float], percentile: float) -> float:
    """Nearest-rank percentile, no interpolation.

    Stated explicitly because it differs from numpy's default (linear interpolation): two people
    reporting "P95" from the same data would otherwise get two numbers. Nearest-rank always returns
    a value that actually occurred, which for a safety tail is the more honest choice.
    """
    if not values:
        raise ValueError("percentile of an empty sequence is undefined")
    if not 0 < percentile <= 100:
        raise ValueError(f"percentile must be in (0, 100], got {percentile!r}")
    ordered = sorted(values)
    rank = math.ceil(percentile / 100 * len(ordered))
    return ordered[max(1, rank) - 1]


# --------------------------------------------------------------------------------------
# Carbohydrate error
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CarbErrorMetrics:
    n: int
    mae_g: float
    #: Signed. Positive means the predictor OVERestimates carbs, which overdoses.
    bias_g: float
    mape_percent: float | None
    #: Meals excluded from MAPE because true carbs were zero (division undefined).
    mape_excluded_zero_carb: int

    def as_rows(self) -> list[tuple[str, str]]:
        mape = "n/a (all meals had zero carbs)" if self.mape_percent is None else f"{self.mape_percent:.1f} %"
        return [
            ("meals scored", str(self.n)),
            ("MAE", f"{self.mae_g:.1f} g"),
            ("signed bias", f"{self.bias_g:+.1f} g"),
            ("MAPE", mape),
            ("excluded from MAPE (zero-carb meals)", str(self.mape_excluded_zero_carb)),
        ]


def carb_error(meals: list[ScoredMeal]) -> CarbErrorMetrics:
    """MAE, signed bias and MAPE together, because each hides what the others show."""
    if not meals:
        raise ValueError("no scored meals")
    errors = [m.predicted_carbs_g - m.true_carbs_g for m in meals]

    # MAPE is undefined for a zero-carb meal. Excluded and counted rather than silently dropped or
    # returned as infinity.
    non_zero = [m for m in meals if m.true_carbs_g != 0]
    excluded = len(meals) - len(non_zero)
    mape = (
        None
        if not non_zero
        else sum(
            abs(m.predicted_carbs_g - m.true_carbs_g) / abs(m.true_carbs_g) for m in non_zero
        )
        / len(non_zero)
        * 100
    )

    return CarbErrorMetrics(
        n=len(meals),
        mae_g=sum(abs(e) for e in errors) / len(errors),
        bias_g=sum(errors) / len(errors),
        mape_percent=mape,
        mape_excluded_zero_carb=excluded,
    )


# --------------------------------------------------------------------------------------
# Interval quality
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class IntervalMetrics:
    n: int
    #: Share of meals where true carbs fall within [low, high], bounds INCLUSIVE.
    coverage: float
    mean_width_g: float
    p95_width_g: float
    max_width_g: float

    def as_rows(self) -> list[tuple[str, str]]:
        return [
            ("interval coverage", f"{self.coverage * 100:.1f} %"),
            ("mean interval width", f"{self.mean_width_g:.1f} g"),
            ("P95 interval width", f"{self.p95_width_g:.1f} g"),
            ("widest interval", f"{self.max_width_g:.1f} g"),
        ]


def interval_quality(meals: list[ScoredMeal]) -> IntervalMetrics:
    """Coverage AND width, from one call.

    They are returned together so they cannot be reported apart: coverage alone is satisfied by
    predicting 0-400 g for every meal, which is useless and would look perfect.
    """
    if not meals:
        raise ValueError("no scored meals")
    covered = sum(
        1 for m in meals if m.interval_low_g <= m.true_carbs_g <= m.interval_high_g
    )
    widths = [m.interval_high_g - m.interval_low_g for m in meals]
    return IntervalMetrics(
        n=len(meals),
        coverage=covered / len(meals),
        mean_width_g=sum(widths) / len(widths),
        p95_width_g=percentile_nearest_rank(widths, 95),
        max_width_g=max(widths),
    )


# --------------------------------------------------------------------------------------
# Dose error - the translation that matters
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DoseErrorMetrics:
    icr_g_per_u: float
    increment_u: float
    n: int
    mean_u: float
    p95_u: float
    max_u: float
    #: threshold in units -> share of meals strictly above it
    share_above: dict[float, float]
    #: threshold in units -> COUNT of meals strictly above it.
    #:
    #: Carried rather than reconstructed as round(share * n): the exact binomial interval for the share
    #: needs an integer, and recovering one from a float is correct right up until it isn't.
    count_above: dict[float, int]


def dose_error(
    meals: list[ScoredMeal],
    icr_g_per_u: float,
    increment_u: float,
    thresholds_u: tuple[float, ...] = DOSE_ERROR_THRESHOLDS_U,
) -> DoseErrorMetrics:
    """Carb error expressed in pen-dialable units, AFTER rounding.

    Rounding first matters: an error smaller than half a pen step is invisible in practice, and
    reporting un-rounded unit error overstates how much harm a small carb error can do.

    Not a dose. See cv_eval/rounding.py.
    """
    if not meals:
        raise ValueError("no scored meals")
    errors = [
        abs(
            carbs_to_units(m.predicted_carbs_g, icr_g_per_u, increment_u)
            - carbs_to_units(m.true_carbs_g, icr_g_per_u, increment_u)
        )
        for m in meals
    ]
    counts = {t: sum(1 for e in errors if e > t) for t in thresholds_u}
    return DoseErrorMetrics(
        icr_g_per_u=icr_g_per_u,
        increment_u=increment_u,
        n=len(errors),
        mean_u=sum(errors) / len(errors),
        p95_u=percentile_nearest_rank(errors, 95),
        max_u=max(errors),
        share_above={t: counts[t] / len(errors) for t in thresholds_u},
        count_above=counts,
    )


def dose_error_sweep(
    meals: list[ScoredMeal],
    icrs: tuple[float, ...] = DEFAULT_ICRS,
    increments: tuple[float, ...] = DEFAULT_INCREMENTS,
) -> list[DoseErrorMetrics]:
    """Every (ICR, increment) pair.

    Swept rather than fixed because the same carb error is a different safety proposition at
    different ratios: 40 g is 2.7 U at ICR 15 and 8 U at ICR 5. A single headline figure would hide
    exactly the population most at risk.
    """
    return [dose_error(meals, icr, inc) for icr in icrs for inc in increments]


# --------------------------------------------------------------------------------------
# Abstention
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AbstentionMetrics:
    total_meals: int
    scored: int
    #: reason string -> count, for meals where the predictor declined to estimate
    abstained_by_reason: dict[str, int] = field(default_factory=dict)

    @property
    def abstained(self) -> int:
        return sum(self.abstained_by_reason.values())

    @property
    def rate(self) -> float:
        return 0.0 if self.total_meals == 0 else self.abstained / self.total_meals

    def as_rows(self) -> list[tuple[str, str]]:
        rows = [
            ("meals in ground truth", str(self.total_meals)),
            ("estimated", str(self.scored)),
            ("abstained", f"{self.abstained} ({self.rate * 100:.1f} %)"),
        ]
        rows.extend(
            (f"  abstained: {reason}", str(count))
            for reason, count in sorted(self.abstained_by_reason.items())
        )
        return rows
