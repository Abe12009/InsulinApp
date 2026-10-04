# @insuliscan/dosing-engine

> **PROTOTYPE - NOT FOR REAL DOSING.** Unvalidated, no clinician review, synthetic data only.
> See the [repository README](../../README.md).

A single pure function. No I/O, no network, no randomness, no clock reads, no dependencies.

```ts
import { calculateDose } from '@insuliscan/dosing-engine';

const result = calculateDose({
  carbsGrams: 60,
  carbsUserConfirmed: true,      // false -> the engine refuses
  currentGlucose: 180,           // mg/dL
  glucoseTimestamp: 1767268800000,
  now: 1767269100000,            // caller supplies the clock
  icr: 10,                       // g of carb per unit
  isf: 50,                       // mg/dL drop per unit
  targetGlucose: 110,
  activeInsulinEvents: [{ units: 2, startedAt: 1767262800000 }],
  penIncrement: 0.5,
  activityReductionPercent: 20,  // optional, 0-50
});

switch (result.kind) {
  case 'RECOMMENDATION':             /* result.doseUnits, result.breakdown */ break;
  case 'REQUIRES_HARD_CONFIRMATION': /* over 15 U - demand an explicit second confirm */ break;
  case 'LOCKOUT':                    /* hypo: show result.protocol, never a number */ break;
  case 'REFUSED':                    /* result.reason, result.detail */ break;
}
```

Optional second argument: `{ iobDurationMinutes, iobModel, iobSubtractionPolicy }`.

## Formulas

```
foodBolus      = carbsGrams / icr

correctionBolus = (currentGlucose - targetGlucose) / isf   when currentGlucose > targetGlucose
                = 0                                        otherwise (never negative)

iob            = SUM over events of  units * remaining(elapsed)
                 elapsed = now - startedAt
                 knee    = iobDuration * 0.5          (bilinear, the default model)

                 remaining(t) = 1 - 0.35 * (t / knee)                  for t <= knee
                              = 0.65 * (1 - (t - knee)/(dur - knee))   for t >  knee
                 clamped to [0, 1]

correction'    = max(0, correctionBolus - iob)             <- IOB hits the correction ONLY

subtotal       = foodBolus + correction'
total          = subtotal - subtotal * (activityReductionPercent / 100)
dose           = roundToIncrement(total, penIncrement)     <- exact ties round DOWN
```

Under the alternative `iobPolicy: 'reduce-total'` the two marked lines change, and nothing else
does:

```
correctionBolus = (currentGlucose - targetGlucose) / isf   ALWAYS - signed, negative below target

correction'    = correctionBolus - iob                     <- no clamp here
subtotal       = max(0, foodBolus + correction')           <- the floor moves to the TOTAL
```

### IOB curve

The default `bilinearIob` is two straight segments: shallow decay while insulin is still
being absorbed, steeper once the activity peak has passed.

```
   1.00 |*--__
        |     `*--__                 shallow: insulin still being absorbed
   0.65 |           `*               <- knee at 50% of duration
        |              `--__
        |                   `--__    steeper: past the activity peak
   0.00 +------------------------*
        0        knee           duration
```

Fraction of a dose still active, 240-minute duration:

| Elapsed | bilinear (default) | linear (alternative) |
|---|---|---|
| 1 h | 0.825 | 0.750 |
| 2 h | 0.650 | 0.500 |
| 3 h | 0.325 | 0.250 |
| 4 h | 0 | 0 |

The bilinear curve retains **more** insulin than linear at every point strictly inside the
duration, so it subtracts more from the correction and suggests **smaller** doses. It is the
more conservative of the two for correction dosing.

`linearIob` remains exported and tested. Use it with
`calculateDose(input, { iobModel: linearIob })`, or supply any other `IobModel`.

## IOB policy - two candidates, for a clinician to choose between

`config.iobPolicy` selects **which dose component insulin-on-board is allowed to reduce**. This is
the most consequential clinical choice in the engine, and the two options can differ by the entire
meal dose.

| | `'correction-only'` (**default**) | `'reduce-total'` (alternative) |
|---|---|---|
| correction below target | clamped to 0 | **signed**, so negative |
| IOB subtraction | `max(0, correction - iob)` | `correction - iob`, unclamped |
| zero floor applied to | the correction component | **the total** |
| can IOB reduce the food bolus? | never | **yes**, whenever IOB exceeds the correction |

### The worked example, both policies on the same numbers

60 g of carbohydrate, ICR 15, glucose **75**, target 110, ISF 50, **4 U** still active, 0.5 U pen.
Every figure below is asserted in `R14` rather than calculated by hand here:

| | `'correction-only'` (default) | `'reduce-total'` |
|---|---|---|
| food bolus | 4.00 U | 4.00 U |
| correction | 0 (clamped) | **-0.70 U** |
| IOB | 4.00 U | 4.00 U |
| correction after IOB | `max(0, 0 - 4)` = 0 | **-4.70 U** |
| subtotal | 4.00 U | `max(0, 4.00 - 4.70)` = **0 U** |
| floor removed | - | 0.70 U |
| **dose** | **4.0 U** | **0.0 U** |
| warning | `BELOW_TARGET_WITH_IOB` | `BELOW_TARGET_WITH_IOB` |

**Neither answer is safe by default, which is the whole problem.** The default gives a full meal
dose to someone at 75 mg/dL with 4 U of insulin still working - a plausible route into
hypoglycaemia. The alternative gives **nothing at all for a 60 g meal** - and if the user eats it
anyway, which they presumably will, that is a plausible route into hyperglycaemia. A clinician has
to pick, and may well want a third behaviour that neither of these implements.

### It is not a below-target-only switch

Worth stating plainly because the name could mislead. At glucose **120** (above target), target 110,
ISF 50, 4 U active, 60 g at ICR 15:

- correction is +0.20 U; `'correction-only'` gives `max(0, 0.2 - 4)` = 0, so the dose is the food
  bolus alone, **4.0 U**
- `'reduce-total'` gives `0.2 - 4` = -3.80 U, so the subtotal is `4.00 - 3.80` = 0.20 U and the dose
  rounds to **0.0 U**

So `'reduce-total'` lets leftover IOB eat into the **food** bolus above target too. That is why the
option is named for the component it reduces rather than for the glucose range.

### Using it, and what it ignores

```ts
calculateDose(input, { iobPolicy: 'reduce-total' });
```

`config.iobSubtractionPolicy` is **ignored** under `'reduce-total'`. The default subtraction
function clamps at zero internally, so honouring it would silently disable the policy; composing
the two knobs would multiply the state space for no benefit. Asserted in `R14`.

Under `'reduce-total'` the breakdown gains `belowZeroFloorUnits`, the units the floor removed, so
`foodBolus + correctionAfterIob + belowZeroFloorUnits == subtotal` still holds and the UI can show
its work. The field is **absent** under the default policy, so the default result is unchanged.

## Gate order

Checks run in this order and the first one to fire wins:

| # | Condition | Result |
|---|---|---|
| 1 | Implausible input (non-finite, out of range, bad event, bad config) | `REFUSED` + reason code |
| 2 | `currentGlucose < 70` | `LOCKOUT` + hypo protocol, **no dose field** |
| 3 | `glucoseTimestamp > now` | `REFUSED: GLUCOSE_TIMESTAMP_IN_FUTURE` |
| 4 | Reading older than 15 min | `REFUSED: GLUCOSE_READING_STALE` |
| 5 | `carbsUserConfirmed !== true` | `REFUSED: CARBS_NOT_USER_CONFIRMED` |
| 6 | **Unrounded** dose > 15 U | `REQUIRES_HARD_CONFIRMATION` |
| 7 | otherwise | `RECOMMENDATION` |

Order 1 before 2: an implausible glucose (e.g. 5 mg/dL) is a sensor or entry fault, so the
engine refuses rather than running the hypo protocol on a number it does not believe.

Order 2 before 4: a 20-minute-old reading of 58 mg/dL still gets the hypo protocol. "Eat 15 g
and retest" is the right action on a stale low, and the retest resolves the staleness.

**The 15 U cap is evaluated against the dose BEFORE pen rounding** (`preRoundingTotalUnits`),
so rounding down can never duck a dose under the cap. A 15.04 U calculation requires hard
confirmation even though the pen will deliver 15.0 U. Conversely a 14.9 U calculation that
rounds *up* to 15.0 U stays a plain recommendation, because the computed dose was under the cap.

Every result carries a `breakdown` except `LOCKOUT` and `REFUSED`, which carry no dose field
at all - the field does not exist on those variants, so a UI cannot render a number for them
even by mistake.

## Warnings

`breakdown.warnings` is a list of typed advisory codes. **A warning never changes the dose
number** - it is information for the UI to surface.

| Code | Fires when | Why it matters |
|---|---|---|
| `BELOW_TARGET_WITH_IOB` | `currentGlucose < targetGlucose` **and** `iob > 0` | The correction is already 0, so IOB reduces nothing and the full food bolus is being recommended while insulin is still active. See assumption 1. |

## Plausibility bounds

| Input | Accepted | Reason code when outside |
|---|---|---|
| `carbsGrams` | finite, 0-400 g | `CARBS_NEGATIVE` / `CARBS_IMPLAUSIBLY_LARGE` / `NON_FINITE_INPUT` |
| `currentGlucose` | 20-600 mg/dL | `GLUCOSE_OUT_OF_RANGE` |
| `icr` | 1-150 g/U | `ICR_OUT_OF_RANGE` |
| `isf` | 5-300 mg/dL per U | `ISF_OUT_OF_RANGE` |
| `targetGlucose` | 70-180 mg/dL | `TARGET_OUT_OF_RANGE` |
| `activityReductionPercent` | 0-50 (default 0) | `ACTIVITY_REDUCTION_OUT_OF_RANGE` |
| `penIncrement` | exactly 0.5 or 1 | `PEN_INCREMENT_UNSUPPORTED` |
| `iobDurationMinutes` | 180-300 (default 240) | `IOB_DURATION_OUT_OF_RANGE` |
| each `activeInsulinEvent` | finite `units` > 0, finite `startedAt` <= `now` | `INSULIN_EVENT_INVALID` |

Out-of-range inputs are **refused, never clamped**. Clamping would silently dose on a number
the user did not enter.

## Device clock

**`now` is trusted completely.** The engine has no clock of its own and no way to tell a
correct `now` from a wrong one, so the 15-minute staleness check is only as reliable as the
timestamp pair it is handed. Two concrete failure modes:

- **Clock runs fast** - a genuinely fresh reading is refused as stale. Annoying, not dangerous.
- **Clock runs slow, or `now` and `glucoseTimestamp` come from different sources** - a reading
  that is really 40 minutes old can present as fresh and be dosed on. **This is the dangerous
  direction**, and the engine cannot detect it: a skewed `now` with a correctly-stamped reading
  is arithmetically indistinguishable from a fresh pair.

**Therefore the mobile layer owns time integrity.** It must:

1. Derive `now` and `glucoseTimestamp` from the **same monotonic source** wherever possible,
   so the age is a difference of two readings of one clock rather than of two clocks.
2. Prefer a device-uptime / monotonic clock for the age calculation, since it cannot be
   changed by the user, a timezone change, or an NTP step.
3. Treat a meter- or CGM-supplied timestamp as belonging to **that device's** clock, and
   reconcile it against the phone's before computing an age.
4. Refuse to call the engine at all if clock skew cannot be bounded (e.g. a large NTP
   correction has just landed, or the user has changed the system time).

Proven by `R13 device clock` in `test/calculate.test.ts`: the engine's output depends only on
the supplied `now` (shift both timestamps by a year and nothing changes), and a 20-minute
skew flips the verdict in both directions. Tracked as **SR-16** in
[`docs/traceability.md`](../../docs/traceability.md).

### How the mobile layer currently meets those obligations

`apps/mobile/src/clock.ts` stamps every instant with **both** clocks - `Date.now()` and
`performance.now()` - and takes elapsed time to be the **larger** of the two differences:

```
elapsed = max(nowWall - stampWall, nowMonotonic - stampMonotonic)
```

Each clock fails in a different direction, and the larger value is always the safer one: it can
only make a reading look more stale and insulin look less active.

| Scenario | wall says | monotonic says | used | result |
|---|---|---|---|---|
| monotonic suspended while the device slept | 30 min | ~0 | wall | refused as stale |
| wall clock moved backwards | −2 h | 30 min | monotonic | refused as stale |
| wall clock moved forwards | +5 h | 2 min | wall | refused, though the reading was fresh |

The third row is a **false refusal**, and it is deliberate: the app cannot distinguish a jumped
clock from a genuinely old reading, so it refuses rather than dose.

The engine itself is unchanged by any of this. The app hands it
`glucoseTimestamp = now − elapsed`, and per IOB event `startedAt = now − elapsed`, so the
engine's own arithmetic sees the conservative age. IOB elapsed is clamped at `>= 0` so a
future-stamped injection becomes "just injected" - the most insulin on board, hence the smallest
dose - rather than refusing the whole calculation with `INSULIN_EVENT_INVALID`. Glucose elapsed is
**not** clamped, because a future-stamped reading should be refused.

**Remaining limits, none of which this layer can fix:**

1. `performance.now()` restarts at zero in a new process, so a stored monotonic stamp is only
   comparable within the session that wrote it. Rows carry a `boot_id`; across a restart only the
   wall clock is available, so **a wall clock moved backwards while the app was closed is
   undetectable**.
2. Skew that existed *before* the app launched is invisible to both clocks. The reading's age is
   therefore always shown on screen for the user to sanity-check.
3. Neither clock is authenticated. A deliberately manipulated device can still present a stale
   reading as fresh; a trusted network time source would be needed to close that, and this
   prototype makes no network calls.
4. The two mechanisms are independent: a wall-clock jump larger than two minutes *also* trips a
   separate skew detector that discards the reading outright. Both firing at once is expected.

---

## ASSUMPTIONS A CLINICIAN MUST REVIEW

Every one of these is a placeholder chosen by an engineer. None is clinically validated.

1. **IOB reduces the correction component only, never the food bolus, and never below zero.**
   This mirrors mainstream pump behaviour. Direct consequence: **when glucose is at or below
   target the correction is already 0, so IOB has no effect and the full food bolus is
   recommended.** Example: glucose 75, target 110, 4 U still active, 60 g carbs at ICR 15 ->
   **4.0 U recommended**. The engine now flags this with the `BELOW_TARGET_WITH_IOB` warning
   but deliberately does **not** change the number. Whether that case should reduce the dose,
   block it, or only warn is a clinical decision, and it is still the most important item on
   this list.
2. **Hypo threshold 70 mg/dL (3.9 mmol/L)**, strict `<`. 70 exactly is allowed to dose.
3. **Hypo protocol: 15 g fast carbs, retest in 15 minutes.** Generic rule-of-15; not
   individualised by weight, by IOB, or by how far below 70 the reading is.
4. **Reading staleness limit 15 minutes**, inclusive (exactly 15:00 old is still usable).
   Assumes fingerstick-style single readings; a CGM with trend arrows would justify different
   handling, and trend is not used at all.
5. **Soft cap 15 U** for a single bolus, evaluated on the unrounded dose. Not weight-based,
   not total-daily-dose-based. A 100 kg adult and a 20 kg child get the same cap.
6. **Bilinear insulin decay: knee at 50% of the duration with 65% of the dose still active
   there, over a 240-minute default (180-300 configurable).** Both knee values are engineering
   choices tuned to retain more insulin early; **neither is fitted to a published curve.**
   - Relative to published rapid-acting-analogue curves (Walsh; the oref0 exponential with a
     ~75-minute activity peak), a **straight line decays too fast in the first hour** - it
     under-estimates remaining insulin exactly when most of the dose is still unabsorbed. That
     is why linear is no longer the default. (An earlier version of this README claimed the
     opposite, that linear "overestimates remaining insulin early"; that was wrong.)
   - The bilinear default errs the other way **late** in the window: at 3 h of a 4 h duration
     it still reports 0.325 of the dose active, where an exponential reference curve is down
     to roughly 0.1. So it will **under-dose corrections late in the window**. Conservative
     for stacking, potentially insufficient for a genuine late high. This trade-off is the
     specific thing to review.
   - A curved model is a drop-in replacement (`config.iobModel`); nothing else in the engine
     encodes pharmacokinetics.
7. **No carbs-on-board / active-carb model.** Only insulin is tracked, not food already eaten.
8. **Activity reduction is a flat percentage of the total, capped at 50%,** applied after the
   correction and IOB. Not time-aware: no distinction between before, during and after exercise.
9. **Exact ties round down** (4.25 U -> 4.0 U at 0.5 increments). Conservative by choice.
   Rounding happens once, at the very end, and **after** the 15 U cap decision.
10. **Carb ceiling 400 g**, inclusive. Chosen to sit well above any real meal (a whole pizza is
    around 300 g) while catching the common decimal slips: 60 typed as 600, or 45 as 450. It does
    **not** catch 30 typed as 300, which is inside the bound - the UI's type-it-back echo is the
    real guard against that. Negative carbs and an over-ceiling value return **different** reason
    codes on purpose, because the two need different things said to the user.
11. **Plausibility bounds** in the table above are engineering guesses at "sane adult ranges".
    Paediatric, pregnancy, and severely insulin-resistant cases may fall legitimately outside
    them and would be refused.
12. **No duplicate-dose / stacking guard beyond IOB.** Calling the engine twice in two minutes
    returns the same number twice; nothing remembers that a dose was already delivered.
13. **`now` is trusted** - see "Device clock" above. The engine cannot detect a wrong device
    clock, so staleness is only as good as the caller's time source. The mobile layer narrows this
    by taking elapsed time from two clocks and believing the larger, but a wall clock moved
    backwards *between sessions* remains undetectable, and no clock on the device is authenticated.
14. **No pen dead-zone handling.** A computed 0.25 U becomes 0 U with no explanation beyond
    the breakdown.
15. **mg/dL only.** No mmol/L path, so no unit-confusion guard (a real and dangerous failure
    mode in a mixed-unit market).
16. **Which IOB policy is correct** - see "IOB policy" above. `'correction-only'` ships as the
    default and gives a full meal dose at 75 mg/dL with 4 U active; `'reduce-total'` exists,
    is tested, and gives 0 U for the same 60 g meal. **An engineer chose which one is the
    default, and that choice is the single largest unreviewed clinical decision in this
    package.** Sub-questions a clinician should answer rather than inherit:
    - Should a low glucose reduce a meal dose at all, or only delay it?
    - Should IOB ever reduce the **food** bolus, which `'reduce-total'` allows above target too?
    - Is flooring at zero right, or should the engine refuse rather than suggest 0 U for a meal
      the user is about to eat?
    - Is a partial reduction - some fraction of the IOB surplus - the answer neither option
      implements?

## Tests

```bash
npm test                      # 130 table-driven + property tests
npm run differential          # 5,125 cases against an independent Python reference
npm run coverage              # fails below 100% branches/functions/lines/statements
```

`docs/traceability.md` maps every safety rule to the tests that prove it.
