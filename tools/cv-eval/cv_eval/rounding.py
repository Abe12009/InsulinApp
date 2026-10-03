"""The ONLY piece of dose arithmetic in this harness, and a fence around it.

What this module computes is NOT a dose. It is a carbohydrate error expressed in insulin units, so
that an error in grams can be read as the thing that actually matters. Converting grams to units
needs exactly two things - the carb ratio and the pen increment - and nothing else here touches
correction, insulin on board, the soft cap, or any of the engine's refusal gates. Those live in
`packages/dosing-engine` and must stay there.

If you find yourself wanting to add a second rule to this file, that is the signal that the harness
is turning into a second dosing engine. Don't.

The rounding rule is transcribed from `packages/dosing-engine/README.md`:

    dose = roundToIncrement(total, penIncrement)     <- exact ties round DOWN

`tests/test_rounding.py` imports the engine's own Python reference and asserts the two agree across a
sweep of values, so drift between them is a test failure rather than a quiet discrepancy.
"""

from __future__ import annotations

import math

#: Float-dust tolerance for tie detection only - never a comparison tolerance anywhere else.
EPSILON = 1e-9

#: Pen increments the engine accepts (README "Plausibility bounds").
SUPPORTED_INCREMENTS: tuple[float, ...] = (0.5, 1.0)


def round_to_increment(units: float, increment: float) -> float:
    """Round to a pen increment. Normal rounding, except an EXACT TIE ROUNDS DOWN.

    Ties round down because insulin errs low: too little means hyperglycaemia, too much can mean a
    seizure. 4.25 U at 0.5 increments becomes 4.0, not 4.5.
    """
    if increment <= 0:
        raise ValueError(f"increment must be positive, got {increment!r}")
    steps = units / increment
    floor_steps = math.floor(steps)
    fraction = steps - floor_steps
    chosen = floor_steps + 1 if fraction - 0.5 > EPSILON else floor_steps
    return chosen * increment


def carbs_to_units(carbs_g: float, icr_g_per_u: float, increment: float) -> float:
    """Grams of carbohydrate as the pen-dialable units they would be covered by.

    This is the food-bolus term alone (carbs / ICR), rounded. It deliberately omits every other part
    of a real dose. Used only to express a carb error in units.
    """
    if icr_g_per_u <= 0:
        raise ValueError(f"icr must be positive, got {icr_g_per_u!r}")
    return round_to_increment(carbs_g / icr_g_per_u, increment)
