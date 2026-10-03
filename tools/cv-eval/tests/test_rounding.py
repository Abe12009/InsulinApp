"""The transcribed rounding rule, cross-checked against the engine's own Python reference.

This harness transcribes `roundToIncrement` from the engine README rather than importing from
`packages/dosing-engine/differential/reference.py`, which is a test fixture and should not become a
product-tool dependency. The risk of transcribing is drift, so the last test here imports that
reference and asserts the two agree across a sweep. Drift is then a failing test, not a discrepancy
nobody notices.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from cv_eval.rounding import SUPPORTED_INCREMENTS, carbs_to_units, round_to_increment

REFERENCE_PATH = (
    Path(__file__).resolve().parents[3]
    / "packages"
    / "dosing-engine"
    / "differential"
    / "reference.py"
)


def _load_engine_reference():
    """Import the engine's Python reference by path - it is not an installed package."""
    spec = importlib.util.spec_from_file_location("engine_reference", REFERENCE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["engine_reference"] = module
    spec.loader.exec_module(module)
    return module


class TestRoundingRule:
    @pytest.mark.parametrize(
        ("value", "increment", "expected"),
        [
            # Exact ties round DOWN - the conservative direction for insulin.
            (4.25, 0.5, 4.0),
            (4.75, 0.5, 4.5),
            (4.5, 1.0, 4.0),
            (5.5, 1.0, 5.0),
            # Just above a tie rounds up.
            (4.2501, 0.5, 4.5),
            (4.5001, 1.0, 5.0),
            # Just below stays down.
            (4.2499, 0.5, 4.0),
            (4.4999, 1.0, 4.0),
            # Exact multiples are unchanged.
            (4.5, 0.5, 4.5),
            (7.0, 1.0, 7.0),
            (0.0, 0.5, 0.0),
            # Small values.
            (0.24, 0.5, 0.0),
            (0.26, 0.5, 0.5),
        ],
    )
    def test_matches_the_readme_rule(self, value: float, increment: float, expected: float) -> None:
        assert round_to_increment(value, increment) == pytest.approx(expected)

    def test_the_result_is_always_an_exact_multiple_of_the_increment(self) -> None:
        for increment in SUPPORTED_INCREMENTS:
            for step in range(0, 400):
                value = step * 0.137  # arbitrary, deliberately not aligned to the increment
                rounded = round_to_increment(value, increment)
                assert (rounded / increment).is_integer()

    def test_a_non_positive_increment_is_rejected(self) -> None:
        for bad in (0, -0.5):
            with pytest.raises(ValueError):
                round_to_increment(4.0, bad)


class TestCarbsToUnits:
    def test_divides_by_the_ratio_then_rounds(self) -> None:
        # 60 g at ICR 8 is 7.5 U exactly, which is already a multiple of 0.5.
        assert carbs_to_units(60, 8, 0.5) == pytest.approx(7.5)
        # On a whole-unit pen 7.5 is an exact tie, so it rounds DOWN to 7.
        assert carbs_to_units(60, 8, 1.0) == pytest.approx(7.0)

    def test_zero_carbs_is_zero_units(self) -> None:
        assert carbs_to_units(0, 12, 0.5) == 0.0

    def test_a_non_positive_ratio_is_rejected(self) -> None:
        for bad in (0, -12):
            with pytest.raises(ValueError):
                carbs_to_units(60, bad, 0.5)


class TestAgreementWithTheEngineReference:
    """The anti-drift guard. If this fails, the two transcriptions have diverged."""

    def test_the_reference_file_is_where_we_expect(self) -> None:
        assert REFERENCE_PATH.exists(), (
            f"engine reference not found at {REFERENCE_PATH}. If it moved, update this test rather "
            "than deleting it - it is the only thing stopping the two rounding rules diverging."
        )

    def test_agrees_across_a_sweep_of_values_and_both_increments(self) -> None:
        reference = _load_engine_reference()
        checked = 0
        for increment in SUPPORTED_INCREMENTS:
            for step in range(0, 2001):
                value = step * 0.01  # 0.00 .. 20.00, hitting exact ties at .25/.5/.75
                assert round_to_increment(value, increment) == pytest.approx(
                    reference.round_to_increment(value, increment)
                ), f"disagreement at value={value} increment={increment}"
                checked += 1
        assert checked == 2 * 2001

    def test_agrees_on_the_exact_ties_specifically(self) -> None:
        reference = _load_engine_reference()
        for value, increment in ((4.25, 0.5), (4.75, 0.5), (4.5, 1.0), (0.25, 0.5), (0.5, 1.0)):
            assert round_to_increment(value, increment) == reference.round_to_increment(
                value, increment
            )
