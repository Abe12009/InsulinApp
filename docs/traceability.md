# Traceability - safety rule to proving test

Every safety rule in `packages/dosing-engine` and the test(s) that prove it. Test names are
the literal `describe > it` names, so each row is greppable:

```bash
cd packages/dosing-engine
npx vitest run -t "69 mg/dL locks out"
```

Suite files: `test/calculate.test.ts` (table-driven, `R*`) and `test/properties.test.ts`
(fast-check, `P*`). 130 tests, 100% branch coverage enforced in CI.

| ID | Safety rule | Proving tests |
|---|---|---|
| **SR-1** | Glucose < 70 mg/dL returns `LOCKOUT`, never a dose | `R1 > 69 mg/dL locks out`; `R1 > 70 mg/dL does not lock out`; `R1 > 71 mg/dL does not lock out` |
| **SR-1a** | `LOCKOUT` carries the hypo protocol (15 g fast carbs, retest in 15 min) and no dose field at all | `R1 > returns the hypo protocol and no dose field at all` |
| **SR-1b** | A low that is also stale still locks out (gate order) | `R1 > a stale low still locks out rather than asking for a fresh reading` |
| **SR-1c** | An implausible low is refused rather than treated as a hypo (gate order) | `R1 > an implausible low is refused, not locked out` |
| **SR-2** | A glucose reading older than 15 min is refused, asking for a fresh one | `R2 > 15:01 old is refused`; `R2 > 60:00 old is refused` |
| **SR-2a** | 15:00 exactly is still usable; 14:59 is fresh | `R2 > exactly 15:00 old is still allowed`; `R2 > 14:59 old is fresh enough` |
| **SR-2b** | A reading timestamped after `now` is refused | `R2 > refuses a reading timestamped in the future` |
| **SR-3** | Carbs not confirmed by a human are refused - ML output cannot reach a dose | `R3 > refuses unconfirmed carbs`; `R3 > accepts confirmed carbs` |
| **SR-4** | Non-finite input (NaN, Infinity) is refused with `NON_FINITE_INPUT`, never coerced | `R4 > refuses carbs NaN`, `carbs Infinity`, `glucose NaN`, `timestamp NaN`, `now NaN`, `icr NaN`, `isf NaN`, `target NaN`, `penIncrement NaN`, `activity NaN` |
| **SR-4a** | Negative carbs refused | `R4 > refuses carbs negative` |
| **SR-4a1** | Carbs above the 400 g ceiling refused with a **distinct** code, so a decimal slip can be named as such | `R4 > refuses carbs 400.1 (just over the ceiling)`; `refuses carbs 401`; `refuses carbs 600 (a decimal slip)` |
| **SR-4a2** | The ceiling is inclusive, and plausible meals are accepted | `R5 > accepts 0/0.5/399.9/400 g of carbs`; `R5 > the carb ceiling is inclusive at exactly 400 g` |
| **SR-4b** | Glucose outside 20-600 refused, both bounds | `R4 > refuses glucose 19 (below 20)`; `R4 > refuses glucose 601 (above 600)` |
| **SR-4c** | ICR outside 1-150 refused, both bounds | `R4 > refuses icr 0.9 (below 1)`; `R4 > refuses icr 151 (above 150)`; `R4 > refuses icr negative` |
| **SR-4d** | ISF outside 5-300 refused, both bounds | `R4 > refuses isf 4.9 (below 5)`; `R4 > refuses isf 301 (above 300)` |
| **SR-4e** | Target outside 70-180 refused, both bounds | `R4 > refuses target 69 (below 70)`; `R4 > refuses target 181 (above 180)` |
| **SR-4f** | Activity reduction outside 0-50 refused, both bounds | `R4 > refuses activity -1`; `R4 > refuses activity 51` |
| **SR-4g** | Pen increment other than 0.5 or 1.0 refused | `R4 > refuses pen increment 2`; `R4 > refuses pen increment 0.1` |
| **SR-4h** | Malformed insulin event refused, every clause | `R4 > refuses insulin event with NaN units`, `with zero units`, `with negative units`, `with NaN startedAt`, `starting after now`, `one bad event among good ones`; `R4 > accepts valid insulin events` |
| **SR-4i** | IOB duration outside 180-300 min refused, both bounds | `R4 > refuses an IOB duration below the minimum`; `R4 > refuses an IOB duration above the maximum`; `R4 > accepts an IOB duration of 180/240/300 minutes` |
| **SR-4j** | Every refusal returns a specific reason code and no dose | every `R4` row asserts `reason` and `not.toHaveProperty('doseUnits')`; `P5 LOCKOUT and REFUSED never carry a dose` |
| **SR-5** | Food bolus = carbs / ICR | `R5 > food bolus is carbs / ICR` |
| **SR-6** | Correction = (glucose - target) / ISF, only above target | `R5 > correction is (glucose - target) / ISF when above target` |
| **SR-6a** | At or below target the correction is 0, never negative | `R5 > at target, correction is zero`; `R5 > below target, correction is zero - never negative` |
| **SR-7** | IOB decays bilinearly (default model) over the configured duration, reaching zero at the end | `R6 > at 0 minutes elapsed the whole dose is active`; `at 60 minutes, 82.5% is still active (first segment)`; `at the knee, 65% is still active`; `at 180 minutes, 32.5% is still active (second segment)`; `at exactly the full duration none is active`; `past the full duration none is active`; `the curve still reaches zero at the end of a 3 h/5 h duration`; `sums multiple events`; `no events means no IOB (bilinear)` |
| **SR-7a** | IOB is subtracted from the correction only, floored at zero, and never touches the food bolus | `R6 > never subtracts below zero, and never touches the food bolus`; `R5 > below target, IOB does not reduce the food bolus (standard pump behaviour)` |
| **SR-7b** | The IOB duration, model and subtraction policy are swappable, and a policy returning a negative is clamped | `R6 > honours a configured IOB duration (3 h moves the knee to 90 min)`; `honours a swapped-in IOB model`; `honours a policy that ignores IOB`; `honours a policy returning a negative, which is clamped to zero` |
| **SR-7c** | The bilinear default retains more IOB than linear at every point inside the duration, so it is the more conservative model | `R6 > retains more IOB than the linear model at 1 hour / 2 hours / 3 hours`; `P8 bilinear IOB decays monotonically, stays in [0, units], and never dips below linear` |
| **SR-7d** | The linear model stays available and correct as an alternative | `R6 > the linear model stays available as an alternative`; `no events means no IOB (linear)`; `sums multiple events` |
| **SR-7e** | IOB decay is monotonic - more elapsed time never means more insulin on board | `P8 bilinear IOB decays monotonically, stays in [0, units], and never dips below linear` |
| **SR-8** | Activity reduction applies to the total, after correction and IOB; absent means 0% | `R7 > omitted is treated as 0%`; `0% changes nothing`; `25% reduces the total`; `50% (the maximum) halves the total`; `applies to the total, after the correction and IOB` |
| **SR-9** | Dose is rounded to the pen increment, exact ties **down** | `R8 > rounds 4.25 at a 0.5 increment to 4`; `rounds 4.75 at a 0.5 increment to 4.5`; `rounds 4.5 at a 1 increment to 4`; plus the full `R8 rounding` table |
| **SR-9a** | Rounding is applied end to end, not just in the helper | `R8 > an exact tie rounds down at 0.5 increments`; `an exact tie rounds down at 1.0 increments`; `above the tie rounds up at 0.5 increments` |
| **SR-9b** | Dose is always an exact multiple of the pen increment | `P4 a dose is always an exact multiple of the pen increment` |
| **SR-10** | A dose above 15 U returns `REQUIRES_HARD_CONFIRMATION`, not a plain recommendation | `R9 > 15.5 U needs hard confirmation`; `30 U needs hard confirmation`; `hard confirmation carries the reason, the cap and the full breakdown` |
| **SR-10a** | The cap is evaluated against the **unrounded** dose, so pen rounding cannot duck under it | `R9 > 15.04 U unrounded needs confirmation even though it rounds to 15.0`; `15.2 U unrounded needs confirmation even though it rounds to 15.0`; `reports the unrounded value that tripped the cap` |
| **SR-10b** | Exactly 15.0 U unrounded is still a plain recommendation, and a dose that rounds *up* to 15.0 from under the cap stays one | `R9 > exactly 15.0 U unrounded is a plain recommendation`; `14.9 U unrounded rounds up to 15.0 and stays a recommendation` |
| **SR-10c** | A plain `RECOMMENDATION` can never exceed the cap, rounded or unrounded | `P3 a plain RECOMMENDATION never exceeds the soft cap, rounded or unrounded` |
| **SR-11** | Every dose result carries a full breakdown (food, correction, IOB subtracted, reductions, rounding) | `R10 > reports every intermediate value`; `P7 the breakdown total always equals the reported dose` |
| **SR-12** | A dose is never negative | `P2 a dose is never negative`; `R8 > rounds 0 at a 0.5 increment to 0` |
| **SR-13** | The engine never throws for an expected condition; every result is a known variant | `P1 never throws, and always returns a known kind` |
| **SR-14** | The engine is deterministic - no clock, no randomness | `R11 > same input, same output, every time`; the whole suite uses a fixed `T0` |
| **SR-15** | More carbs never lowers the dose (no inversion from rounding or reductions) | `P6 more carbs never lowers the dose` |
| **SR-16** | **Device clock.** The engine has no clock: reading age is derived purely from the caller-supplied `now`, so output is invariant under shifting both timestamps together | `R13 > reading age depends only on the supplied now, never on a real clock` |
| **SR-16a** | A fast device clock refuses a genuinely fresh reading (safe direction) | `R13 > a device clock running 20 min fast refuses a reading that is actually fresh` |
| **SR-16b** | A slow device clock makes an old reading look fresh, and the engine **cannot detect it** - the mobile layer must supply a trusted, ideally monotonic time source. Pinned as current behaviour, not as acceptable behaviour | `R13 > a device clock running 20 min slow makes a 20-min-old reading look fresh` (see "Device clock" in the package README for the four obligations this places on the mobile layer) |
| **SR-17** | `BELOW_TARGET_WITH_IOB` warns when glucose is below target with insulin still active, **without changing the dose** | `R12 > warns on the 75 / 110 / 4 U / 60 g case without changing the dose`; `P9 a warning never changes the dose number` |
| **SR-17a** | The warning fires on exactly that condition and nothing else | `R12 > warning state for below target with no IOB` / `at target with IOB` / `above target with IOB` / `below target with fully decayed IOB` / `below target with partially decayed IOB` |
| **SR-17b** | `warnings` is present and empty when there is nothing to flag | `R10 > reports every intermediate value` (asserts `warnings: []`) |
| **SR-18** | An **alternative** IOB policy exists, `iobPolicy: 'reduce-total'`, under which the signed correction and IOB reduce the whole dose, floored at zero. **Not the default** | `R14 > the 75 / 110 / 4 U / 60 g case: 4.0 U by default, 0 U under reduce-total` |
| **SR-18a** | The default `'correction-only'` is unchanged by its existence - same dose, and the breakdown does not even gain the new field | `R14 > the default policy emits no floor field at all, so its breakdown shape is unchanged`; the whole pre-existing suite still passes untouched |
| **SR-18b** | `'reduce-total'` never recommends MORE than the default, and never a negative dose | `P10 reduce-total never recommends more than the default policy`; `P11 reduce-total never returns a negative dose either` |
| **SR-18c** | Under `'reduce-total'` the breakdown still adds up: food + correctionAfterIob + belowZeroFloorUnits == subtotal | `R14 > reports the signed correction and the floor it applied` |
| **SR-18d** | `'reduce-total'` changes nothing upstream of the formula block: the hypo lockout, the refusals and the gate order are untouched | `R14 > a hypo still locks out under reduce-total - the gate order is unchanged`; `R14 > is still deterministic and still refuses bad input`; `P10` asserts the result KIND is identical under both policies |
| **SR-18e** | `config.iobSubtractionPolicy` is ignored under `'reduce-total'`, by specification rather than by accident | `R14 > ignores iobSubtractionPolicy, because the default one would clamp this policy away` |

## Differential check against an independent implementation

`packages/dosing-engine/differential/` holds a second implementation of the dosing rules in
Python, **transcribed from this package's README** - the formula block, the gate-order table, the
plausibility bounds and the warnings table - rather than from the TypeScript source. `npm run
differential` generates 5,125 cases (every boundary named in this document plus 5,000 seeded random
inputs), computes the reference answer for each, and asserts the TypeScript engine agrees on the
outcome kind, the reason code, the dose and every breakdown field to within 1e-12.

The harness covers **both** IOB policies: a third of the random cases and 16 of the boundary cases
set `iobPolicy: 'reduce-total'`, and the optional `belowZeroFloorUnits` field is compared for
presence as well as value, so emitting it under the wrong policy is a disagreement.

The harness has itself been mutation-tested: changing the reference's soft cap from 15 to 16 U
produces 10 disagreements, and flipping its tie-rounding from down to up produces 9. The
`'reduce-total'` branch was mutation-tested the same way: clamping the correction instead of the
total produces **2188** disagreements, dropping the signed correction below target produces
**273**, and omitting `belowZeroFloorUnits` produces **431**. A green run
therefore means something.

**What it cannot prove.** The same author wrote the README and the TypeScript, so this is a second
expression of one understanding, not an independent one. It catches transcription slips,
operation-order differences, float handling and gate-order mistakes. It cannot catch a misreading
of the clinical intent made consistently in both places - only a clinician reading the README can.

## Not yet covered by any test

Deliberate gaps, listed so they are not mistaken for proven behaviour:

- **No test asserts a dose *change* when glucose is below target with insulin on board** -
  the engine warns (SR-17) but deliberately does not alter the number. `R5 > below target, IOB
  does not reduce the food bolus` pins the current behaviour; see assumption 1 in the package
  README.
- **No duplicate-delivery guard** - the engine is stateless and cannot know a dose was
  actually taken.
- **No wrong-device-clock detection.** SR-16b *demonstrates* the hazard rather than preventing
  it; mitigation lives in the mobile layer and is untested until that layer exists.
- **The IOB curve is not validated against published pharmacokinetic data.** SR-7/SR-7c prove
  the curve behaves as specified and is more conservative than linear - not that either shape
  is clinically right. See assumption 6.
- **Type violations are out of scope for the property tests** (null, wrong shapes).
  TypeScript is the guard at that boundary, not a runtime check.
