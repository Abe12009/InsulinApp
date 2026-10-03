"""Confidence intervals: the shared type, the shared confidence level, and the exact binomial method.

Two methods live in this harness and they are not interchangeable:

- **Clopper-Pearson exact**, here, for the threshold shares. "How many meals were more than 1 U out" is
  a count of events in n independent trials - exactly the binomial setting - so an exact interval is
  available and is strictly better than resampling.
- **Percentile bootstrap** (`bootstrap.py`) for MAE and signed bias, which are means of a continuous,
  skewed quantity with no binomial structure to exploit.

The reason the shares moved: a bootstrap cannot bound a count it never observed. With 0 of 25 meals above
the threshold, every resample contains zero events, so the bootstrap interval is [0, 0] and bounds
nothing. The exact method reasons about the parameter rather than the sample and gives [0, 13.7 %] - and
on a safety threshold that upper bound is the entire point, the difference between "we have no idea" and
"we can rule out worse than one meal in seven".

Clopper-Pearson is **conservative**: its true coverage is at or above nominal, never below. That is the
opposite direction from the bootstrap's measured undercoverage on skewed data (see
`tests/test_bootstrap.py`), so the two CI columns in the report now err in opposite directions. A
statistician should know that rather than discover it; it is written down in README.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

#: Nominal coverage of every interval in this harness, as a fraction. ONE constant for both methods - two
#: names for one number is how they drift apart.
#:
#: PLACEHOLDER. 0.95 is convention, not a decision anyone made about this project. A clinician or
#: statistician may well want something else for a safety figure. Flagged.
CONFIDENCE_LEVEL = 0.95

METHOD_BOOTSTRAP = "percentile bootstrap"
METHOD_EXACT = "Clopper-Pearson exact"

#: Bisection tolerance on p. Well inside the precision anything is reported at (one decimal place of a
#: percentage), and about 40 halvings of [0, 1].
_TOLERANCE = 1e-12


@dataclass(frozen=True)
class ConfidenceInterval:
    low: float
    high: float
    #: Every resample produced the same value, so the interval bounds nothing. A BOOTSTRAP concept only:
    #: an exact interval never sets this, because a zero count is genuinely bounded.
    degenerate: bool
    #: Which method produced this. The report puts a bootstrap interval and an exact one in adjacent
    #: columns, so a reader must be able to tell them apart without consulting the source.
    method: str = METHOD_BOOTSTRAP
    #: Nominal coverage, carried so a reader never has to guess which interval they are looking at.
    confidence: float = CONFIDENCE_LEVEL
    #: None for an exact method - there were no resamples.
    resamples: int | None = None

    @property
    def width(self) -> float:
        return self.high - self.low

    def describe(self, unit: str = "", precision: int = 1) -> str:
        suffix = f" {unit}" if unit else ""
        return f"[{self.low:.{precision}f}, {self.high:.{precision}f}]{suffix}"

    def scaled(self, factor: float) -> ConfidenceInterval:
        """The same interval in another unit - used to report a proportion as a percentage.

        Exists so an interval and the point estimate it bounds cannot end up in different units, which
        has happened here once already: "2.2 % [0.0, 0.1]" reads as a tight interval rather than a bug.
        """
        return ConfidenceInterval(
            low=self.low * factor,
            high=self.high * factor,
            degenerate=self.degenerate,
            method=self.method,
            confidence=self.confidence,
            resamples=self.resamples,
        )


def _log_binomial_pmf(k: int, n: int, p: float) -> float:
    """log P(X = k) for X ~ Binomial(n, p)."""
    if p <= 0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1:
        return 0.0 if k == n else -math.inf
    log_choose = math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
    return log_choose + k * math.log(p) + (n - k) * math.log1p(-p)


def binomial_tail_at_least(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p). Increasing in p."""
    if k <= 0:
        return 1.0
    return sum(math.exp(_log_binomial_pmf(i, n, p)) for i in range(k, n + 1))


def binomial_tail_at_most(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p). Decreasing in p."""
    if k >= n:
        return 1.0
    return sum(math.exp(_log_binomial_pmf(i, n, p)) for i in range(0, k + 1))


def _bisect(target: float, evaluate, increasing: bool) -> float:
    """The p in [0, 1] where `evaluate(p) == target`, by bisection.

    Bisection rather than a closed form because the closed form needs an inverse incomplete beta, which
    is not in the standard library. Each tail is monotone in p, so bisection is unconditionally safe -
    no starting guess to get wrong, no convergence to worry about.

    Cost is O(n) per evaluation and about 40 evaluations per bound, which is microseconds at the sample
    sizes this harness sees. If that ever stops being true, the upgrade is a regularised incomplete beta
    rather than a cleverer search.
    """
    low, high = 0.0, 1.0
    while high - low > _TOLERANCE:
        middle = (low + high) / 2
        if (evaluate(middle) < target) == increasing:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def clopper_pearson(
    events: int, trials: int, confidence: float = CONFIDENCE_LEVEL
) -> ConfidenceInterval:
    """Exact binomial confidence interval for a proportion, as a FRACTION in [0, 1].

    Inverts the binomial test: the interval is every p that the observed count would not reject at
    `1 - confidence`. Concretely, with alpha = 1 - confidence:

        lower = the p where P(X >= events | trials, p) = alpha/2,  and 0 when events = 0
        upper = the p where P(X <= events | trials, p) = alpha/2,  and 1 when events = trials

    Both tails are trimmed by alpha/2, not alpha: trimming the full alpha from each end would produce a
    90 % interval wearing a 95 % label.

    The two edge cases are the reason this function exists. At events = 0 the lower bound is genuinely 0,
    but the upper bound is NOT - it is 1 - (alpha/2)^(1/trials), which is 13.7 % at 25 trials. At
    events = trials the upper bound is 1 and the lower bound is not. Never `degenerate`: a count of zero
    is an observation, not an absence of one.
    """
    if trials <= 0:
        raise ValueError(f"trials must be positive, got {trials!r}")
    if not 0 <= events <= trials:
        raise ValueError(f"events must be in 0..{trials}, got {events!r}")
    if not 0 < confidence < 1:
        raise ValueError(f"confidence must be in (0, 1), got {confidence!r}")

    tail = (1 - confidence) / 2
    low = (
        0.0
        if events == 0
        else _bisect(tail, lambda p: binomial_tail_at_least(events, trials, p), increasing=True)
    )
    high = (
        1.0
        if events == trials
        else _bisect(tail, lambda p: binomial_tail_at_most(events, trials, p), increasing=False)
    )
    return ConfidenceInterval(
        low=low,
        high=high,
        degenerate=False,
        method=METHOD_EXACT,
        confidence=confidence,
        resamples=None,
    )
