"""Percentile bootstrap confidence intervals for the per-dish figures.

Why at all: a point MAE of 12 g prints identically whether it came from 20 meals or 200. The interval is
the only thing on the page that tells a reviewer which of those they are looking at.

Three decisions worth knowing:

1. **Resampling is at the MEAL level**, because that is the unit of independence. Resampling component
   rows would treat the three rows of one tagine as three independent observations and shrink every
   interval - the dataset would look larger than it is, which is the exact failure the intervals exist
   to prevent.
2. **Seeded, per dish.** Every draw comes from a `random.Random` instance seeded from the dish id, never
   from the global module RNG. Two runs of the report are byte-identical, and a dish's interval does not
   shift because another dish was added to the file.
3. **Degeneracy is flagged, not hidden.** When every resample produces the same value the interval
   bounds nothing, and says so rather than presenting a zero width as precision.

Used for MAE and signed bias ONLY. The threshold shares use an exact binomial interval
(`intervals.clopper_pearson`), because a bootstrap cannot bound a count it never observed: with 0 of 25
meals above the threshold, every resample has zero events and the interval is a useless [0, 0]. Read
`intervals.py` before moving anything back here.

This is the offline harness. The dosing engine remains a pure function with no randomness in it; nothing
in this module ships to a device.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from typing import TypeVar

from .intervals import CONFIDENCE_LEVEL, METHOD_BOOTSTRAP, ConfidenceInterval
from .metrics import percentile_nearest_rank

#: Resamples per interval.
#:
#: PLACEHOLDER. 2000 is the number usually quoted for a percentile bootstrap and is enough that the
#: Monte Carlo noise is small next to the sampling noise it is measuring, but nobody qualified has set
#: it for this application. Flagged for a statistician. Lower it if a full run becomes slow; the cost is
#: a wobblier interval, not a wrong one.
BOOTSTRAP_RESAMPLES = 2000

#: Base seed. The VALUE is arbitrary and meaningless; the fixity is the entire point - an unseeded
#: bootstrap gives a different interval every run, and a figure that moves when nothing changed is a
#: figure nobody can review. Flagged only so a statistician knows a seed exists.
BOOTSTRAP_SEED = 20261003

T = TypeVar("T")


def _interval(values: list[float], confidence: float, resamples: int) -> ConfidenceInterval:
    """Percentile interval from a resample distribution.

    Both tails are trimmed by half the remaining mass: at 95% that is the 2.5th and 97.5th percentiles.
    Trimming `1 - confidence` from each end instead would produce a 90% interval wearing a 95% label.
    """
    alpha = (1 - confidence) / 2
    low = percentile_nearest_rank(values, alpha * 100)
    high = percentile_nearest_rank(values, (1 - alpha) * 100)
    return ConfidenceInterval(
        low=low,
        high=high,
        degenerate=math.isclose(low, high) and all(math.isclose(v, values[0]) for v in values),
        method=METHOD_BOOTSTRAP,
        confidence=confidence,
        resamples=resamples,
    )


def bootstrap_intervals(
    sample: Sequence[T],
    statistics: dict[str, Callable[[Sequence[T]], float]],
    seed_key: str,
    confidence: float = CONFIDENCE_LEVEL,
    resamples: int = BOOTSTRAP_RESAMPLES,
    base_seed: int = BOOTSTRAP_SEED,
) -> dict[str, ConfidenceInterval]:
    """Confidence intervals for several statistics of one sample.

    All statistics are evaluated on the SAME resamples, in one pass. That is four times cheaper than
    four separate bootstraps over the same data, and it makes the intervals mutually coherent rather
    than four unrelated resamplings of the same sample.

    `seed_key` makes the result depend on which dish this is and on nothing else - not on how many other
    dishes are in the file, not on the order they were iterated in.
    """
    if not sample:
        raise ValueError("cannot bootstrap an empty sample")
    if not statistics:
        raise ValueError("no statistics given")
    if not 0 < confidence < 1:
        raise ValueError(f"confidence must be in (0, 1), got {confidence!r}")
    if resamples < 2:
        raise ValueError(f"resamples must be at least 2, got {resamples!r}")

    rng = random.Random(f"{base_seed}:{seed_key}")
    n = len(sample)
    distributions: dict[str, list[float]] = {name: [] for name in statistics}

    for _ in range(resamples):
        # With replacement, and exactly n draws. Without replacement every resample would be the
        # original sample reordered, and every interval would collapse to zero width.
        resample = [sample[rng.randrange(n)] for _ in range(n)]
        for name, statistic in statistics.items():
            distributions[name].append(statistic(resample))

    return {
        name: _interval(values, confidence, resamples)
        for name, values in distributions.items()
    }
