"""The exact binomial (Clopper-Pearson) interval.

No synthetic dataset needed: this is arithmetic with known answers. Three kinds of check:

1. **Published values** from a Clopper-Pearson table, to 1e-4.
2. **The defining property**, which is stronger than any table: at the returned lower bound the tail
   probability P(X >= k) equals alpha/2 exactly, and at the upper bound P(X <= k) does. A table can be
   mistranscribed; this cannot.
3. **Closed forms** for the two edge cases, which are the whole reason the method was introduced:
   upper = 1 - (alpha/2)^(1/n) at k=0, and lower = (alpha/2)^(1/n) at k=n.
"""

from __future__ import annotations

import pytest

from cv_eval.intervals import (
    CONFIDENCE_LEVEL,
    METHOD_EXACT,
    binomial_tail_at_least,
    binomial_tail_at_most,
    clopper_pearson,
)

TAIL = (1 - CONFIDENCE_LEVEL) / 2


class TestPublishedValues:
    @pytest.mark.parametrize(
        ("events", "trials", "low", "high"),
        [
            (0, 10, 0.0, 0.308497),
            (0, 25, 0.0, 0.137185),
            (1, 10, 0.002529, 0.445016),
            (2, 20, 0.012349, 0.316983),
            (3, 10, 0.066740, 0.652453),
            (5, 10, 0.187086, 0.812914),
            (10, 10, 0.691503, 1.0),
            (25, 25, 0.862815, 1.0),
            (1, 25, 0.001012, 0.203517),
            (2, 25, 0.009840, 0.260306),
        ],
    )
    def test_matches_a_clopper_pearson_table(
        self, events: int, trials: int, low: float, high: float
    ) -> None:
        interval = clopper_pearson(events, trials)
        assert interval.low == pytest.approx(low, abs=1e-4)
        assert interval.high == pytest.approx(high, abs=1e-4)

    def test_the_case_from_the_brief(self) -> None:
        # 0 of 25 at 95 % is about 13.7 % upper - the number that motivated replacing the bootstrap.
        interval = clopper_pearson(0, 25)
        assert interval.high == pytest.approx(0.1372, abs=1e-4)


class TestDefiningProperty:
    """At each bound, the binomial tail probability is exactly alpha/2. This IS the definition."""

    @pytest.mark.parametrize("trials", [5, 10, 25, 40, 100])
    def test_the_lower_bound_puts_alpha_over_two_in_the_upper_tail(self, trials: int) -> None:
        for events in range(1, trials + 1):  # k=0 has lower bound 0 by definition, not by inversion
            interval = clopper_pearson(events, trials)
            assert binomial_tail_at_least(events, trials, interval.low) == pytest.approx(
                TAIL, abs=1e-9
            )

    @pytest.mark.parametrize("trials", [5, 10, 25, 40, 100])
    def test_the_upper_bound_puts_alpha_over_two_in_the_lower_tail(self, trials: int) -> None:
        for events in range(0, trials):  # k=n has upper bound 1 by definition
            interval = clopper_pearson(events, trials)
            assert binomial_tail_at_most(events, trials, interval.high) == pytest.approx(
                TAIL, abs=1e-9
            )

    @pytest.mark.parametrize("confidence", [0.80, 0.90, 0.95, 0.99])
    def test_the_property_holds_at_any_confidence_level(self, confidence: float) -> None:
        tail = (1 - confidence) / 2
        interval = clopper_pearson(7, 30, confidence=confidence)
        assert binomial_tail_at_least(7, 30, interval.low) == pytest.approx(tail, abs=1e-9)
        assert binomial_tail_at_most(7, 30, interval.high) == pytest.approx(tail, abs=1e-9)


class TestEdgeCases:
    """The two cases the brief names, and the reason an exact method was needed at all."""

    @pytest.mark.parametrize("trials", [1, 5, 10, 20, 25, 40, 100])
    def test_zero_events_gives_an_upper_bound_above_zero(self, trials: int) -> None:
        interval = clopper_pearson(0, trials)
        assert interval.low == 0.0
        assert interval.high > 0.0
        # The closed form that falls out of the defining equation at k=0.
        assert interval.high == pytest.approx(1 - TAIL ** (1 / trials), abs=1e-9)

    @pytest.mark.parametrize("trials", [1, 5, 10, 20, 25, 40, 100])
    def test_all_events_gives_a_lower_bound_below_one(self, trials: int) -> None:
        interval = clopper_pearson(trials, trials)
        assert interval.high == 1.0
        assert interval.low < 1.0
        assert interval.low == pytest.approx(TAIL ** (1 / trials), abs=1e-9)

    def test_zero_events_is_never_called_degenerate(self) -> None:
        # A count of zero is an observation, not an absence of one. The bootstrap had to call this
        # degenerate because it cannot resample an unobserved event; the exact method has no such
        # limitation and must not inherit the label.
        interval = clopper_pearson(0, 25)
        assert interval.degenerate is False
        assert interval.method == METHOD_EXACT
        assert "unbounded" not in interval.describe("%")

    def test_a_single_trial_is_handled(self) -> None:
        assert clopper_pearson(0, 1).high == pytest.approx(0.975, abs=1e-9)
        assert clopper_pearson(1, 1).low == pytest.approx(0.025, abs=1e-9)

    def test_an_exact_interval_records_no_resample_count(self) -> None:
        assert clopper_pearson(3, 20).resamples is None


class TestInvariants:
    @pytest.mark.parametrize("trials", [1, 2, 7, 20, 25, 50])
    def test_the_interval_always_brackets_the_point_estimate(self, trials: int) -> None:
        # The invariant a wrong-tail or swapped-bound bug breaks first.
        for events in range(trials + 1):
            interval = clopper_pearson(events, trials)
            assert interval.low <= events / trials <= interval.high

    @pytest.mark.parametrize("trials", [5, 20, 50])
    def test_bounds_stay_inside_zero_and_one(self, trials: int) -> None:
        for events in range(trials + 1):
            interval = clopper_pearson(events, trials)
            assert 0.0 <= interval.low <= interval.high <= 1.0

    def test_more_data_at_the_same_rate_narrows_the_interval(self) -> None:
        widths = [clopper_pearson(n // 10, n).width for n in (20, 50, 100, 400)]
        assert widths == sorted(widths, reverse=True)

    def test_a_higher_confidence_level_widens_the_interval(self) -> None:
        narrow = clopper_pearson(5, 40, confidence=0.80)
        wide = clopper_pearson(5, 40, confidence=0.99)
        assert wide.low < narrow.low
        assert wide.high > narrow.high

    def test_the_interval_is_symmetric_under_swapping_events_and_non_events(self) -> None:
        # p and 1-p are the same problem viewed from the other side, so the bounds mirror.
        low_side = clopper_pearson(3, 20)
        high_side = clopper_pearson(17, 20)
        assert low_side.low == pytest.approx(1 - high_side.high, abs=1e-9)
        assert low_side.high == pytest.approx(1 - high_side.low, abs=1e-9)

    def test_scaling_to_percent_keeps_the_bracket(self) -> None:
        interval = clopper_pearson(3, 20).scaled(100)
        assert interval.low <= 15.0 <= interval.high
        assert interval.method == METHOD_EXACT
        assert interval.describe("%") == "[3.2, 37.9] %"


class TestConservatism:
    """Clopper-Pearson over-covers. Recorded here rather than left to be discovered.

    This is the opposite direction from the percentile bootstrap, which under-covers on skewed data (see
    test_bootstrap.py). The report now carries one of each, so the two CI columns err opposite ways and
    a reviewer should be told.
    """

    def test_actual_coverage_is_at_or_above_nominal(self) -> None:
        # Exact rather than simulated: sum the binomial probability of every outcome whose interval
        # contains the true p. No RNG, so no seed and no flake.
        for p in (0.02, 0.1, 0.3, 0.5):
            trials = 40
            covered = sum(
                _binomial_pmf(k, trials, p)
                for k in range(trials + 1)
                if clopper_pearson(k, trials).low <= p <= clopper_pearson(k, trials).high
            )
            assert covered >= CONFIDENCE_LEVEL, f"p={p} covered {covered:.4f}"

    def test_the_over_coverage_is_real_and_sometimes_large(self) -> None:
        # At a small rate the discreteness of the binomial makes the interval markedly conservative.
        trials = 40
        covered = sum(
            _binomial_pmf(k, trials, 0.02)
            for k in range(trials + 1)
            if clopper_pearson(k, trials).low <= 0.02 <= clopper_pearson(k, trials).high
        )
        assert covered > 0.98, f"expected marked over-coverage, got {covered:.4f}"


class TestGuards:
    @pytest.mark.parametrize(
        ("events", "trials"),
        [(-1, 10), (11, 10), (0, 0), (0, -5), (5, 2)],
    )
    def test_impossible_counts_are_rejected(self, events: int, trials: int) -> None:
        with pytest.raises(ValueError):
            clopper_pearson(events, trials)

    @pytest.mark.parametrize("confidence", [0.0, 1.0, -0.5, 1.5])
    def test_a_nonsense_confidence_level_is_rejected(self, confidence: float) -> None:
        with pytest.raises(ValueError):
            clopper_pearson(3, 20, confidence=confidence)

    def test_a_large_n_does_not_overflow(self) -> None:
        # The reason the pmf is computed in log space: comb(1200, 600) converted to float overflows, and
        # a silently wrong interval on a big dataset is not a trade worth making.
        interval = clopper_pearson(500, 1200)
        assert interval.low <= 500 / 1200 <= interval.high
        assert interval.width < 0.1


def _binomial_pmf(k: int, n: int, p: float) -> float:
    import math

    return math.comb(n, k) * p**k * (1 - p) ** (n - k)
