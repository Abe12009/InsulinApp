# ADR 0003 - Number handling and rounding

- **Status:** accepted, amended 2026-10-01
- **Date:** 2026-10-01

## Context

Dose arithmetic looks like money arithmetic, and money arithmetic in binary floating point is
a classic source of defects. The reflex is to reach for a decimal library. The question is
whether that reflex is right here, because the output is physically quantised in a way money
is not: an insulin pen can only deliver whole dial clicks of 0.5 U or 1.0 U.

## Decision

**Plain `number` throughout. No decimal library.**

The reasoning:

1. **The output is exact regardless.** 0.5 and 1.0 are exactly representable in IEEE-754, so
   `integerSteps * increment` is exact. The final dose is always an exact multiple of the pen
   increment with no tolerance needed - asserted as property **P4**
   (`Number.isInteger(dose / increment)`).
2. **Intermediate values are divisions, not sums of currency.** `carbs / icr` is `60 / 13` -
   irrational-looking in any base. A decimal library does not make it exact, it just moves the
   representation error. There is no accumulation loop here: the engine performs a fixed,
   shallow sequence of operations, so error does not compound.
3. **The quantisation step dwarfs the error.** Float error is ~1e-16; the smallest deliverable
   difference is 0.5 U. Nothing short of an error 10^15 times larger can change the delivered
   dose.
4. **Cost.** A decimal dependency in an on-device package means bundle size, a supply-chain
   surface, and `.plus()/.div()` call chains in the one piece of code that most needs to be
   readable at a glance by a reviewer who is not a JavaScript programmer.

### Rounding

One rounding operation, at the very end, in `roundToIncrement`:

```ts
const steps = dose / increment;
const floorSteps = Math.floor(steps);
const fraction = steps - floorSteps;
return (fraction - 0.5 > EPSILON ? floorSteps + 1 : floorSteps) * increment;
```

- Normal half-up rounding, **except an exact tie rounds DOWN**. Insulin errs low: too little
  insulin means hyperglycaemia, too much can mean a seizure. 4.25 U -> 4.0 U at 0.5 increments.
- `EPSILON = 1e-9` exists for exactly one job: stopping float dust from making a true tie read
  as "just above the tie" and rounding up. It is a *tie-detection* tolerance, never a
  comparison tolerance anywhere else in the engine.
- Rounding happens **once, at the end**, after the correction, IOB and activity reduction.
  Rounding intermediates would let three sub-half-click errors stack into a real one.

### Everything else about numbers

- **Timestamps are `number` epoch milliseconds**, never `Date`. Serialisable, comparable,
  no timezone, and nothing inside the engine can construct "now".
- **Non-finite inputs are refused, not coerced.** `NaN` propagates silently through arithmetic
  and every comparison against it is false, which is exactly how a bad reading would slip past
  a range check. `Number.isFinite` on every numeric field, first, before anything else.
- **Out-of-range inputs are refused, not clamped.** Clamping would dose on a number the user
  never entered.

## Amendment, 2026-10-01 - the soft cap reads the unrounded dose

**The 15 U hard-confirmation gate is evaluated against `preRoundingTotalUnits`, not against the
rounded dose.**

The original version checked the rounded dose, which meant a 15.2 U calculation rounded down to
15.0 U and was returned as a plain `RECOMMENDATION`. That let pen rounding quietly disarm a
safety gate: the arithmetic said "over the cap", and a presentation-layer concern - what the pen
can physically dial - decided it was not. Those are different questions. The cap is about the
magnitude of the computed dose; rounding is about what the hardware can deliver.

- A **15.04 U** calculation now requires hard confirmation, even though the pen delivers 15.0 U.
- A **14.9 U** calculation that rounds *up* to 15.0 U stays a plain recommendation, because the
  computed dose was under the cap. The asymmetry is intentional and follows from the same rule:
  the gate reads the computed number, and the computed number was 14.9.

Order of operations is now: compute -> round -> build the breakdown -> **test the unrounded
total against the cap**. The reported `doseUnits` is still the rounded, dialable value in both
variants; `breakdown.preRoundingTotalUnits` is what the gate read.

## Consequences

- Positive: zero runtime dependencies; the arithmetic reads like the formulas in the README.
- Positive: the "always a multiple of the increment" guarantee is exact, not approximate.
- Negative: breakdown fields carry float dust (`preRoundingTotalUnits` of
  `7.199999999999999`). The UI must format them; it must never re-round them. Tests use
  `toBeCloseTo` for intermediates and exact equality for the final dose.
- Negative: if a future pen uses an increment that is not binary-exact (0.1 U, say), this ADR
  must be revisited - the exactness guarantee would no longer hold.
