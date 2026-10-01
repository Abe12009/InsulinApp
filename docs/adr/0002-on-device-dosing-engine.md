# ADR 0002 - On-device, pure-function dosing engine

- **Status:** accepted, amended 2026-10-01
- **Date:** 2026-10-01

## Context

The app suggests insulin doses. Insulin is a high-alert medication; an incorrect suggestion
can cause severe hypoglycaemia. Two risks dominate:

1. **Availability.** A user standing in front of a meal with no signal must still get a dose
   suggestion, or they will guess.
2. **Provenance.** A machine-learning carb estimate is a guess with no error bound. If it can
   flow into a dose without a human in the loop, the app is an unsupervised dosing device.

## Decision

**The dose is computed on the device, by a pure function, from human-confirmed inputs only.**

- **On-device.** The engine ships inside the app bundle. It works offline, and there is no
  request to lose, retry, time out or serve stale. **The backend never computes a dose** and
  never needs to be trusted or audited for dosing correctness - which keeps the entire server,
  its deploys and its rollbacks out of the safety-critical path.
- **Pure.** No I/O, no network, no randomness, no clock reads. `now` is an argument. Given the
  same inputs the engine returns the same output forever, so any reported dose can be
  reproduced exactly in a test from the logged inputs.
- **ML is firewalled.** `calculateDose` takes `carbsUserConfirmed` and **refuses outright** if
  it is not `true`. The ML output cannot reach a dose without a human pressing confirm. The
  flag is a required input, not a default.
- **Typed results, never exceptions.** Every expected condition - hypo, stale reading,
  unconfirmed carbs, implausible input, over-cap dose - is a variant of a discriminated union
  with a reason code. A thrown exception can be swallowed by a `catch` and leave a UI showing
  a stale number; a returned variant must be handled by the `switch`. `LOCKOUT` and `REFUSED`
  carry **no dose field at all**, so no UI can render a number for them by accident.

### Gate order

`implausible input` -> `hypo lockout` -> `future/stale reading` -> `carbs unconfirmed` ->
`soft cap`.

- Implausibility first: a 5 mg/dL reading is a fault, not a hypo. Running the hypo protocol on
  a number the engine does not believe is itself a hazard.
- Hypo before staleness: a 20-minute-old 58 mg/dL still earns "15 g of carbs, retest in 15
  minutes". The retest also resolves the staleness. (**Flagged for clinician review.**)

### IOB as one swappable policy

Two seams, both in `src/iob.ts`, both injectable through the second argument:

- `iobModel` - the shape of insulin action. Default `bilinearIob`: two straight segments on
  the IOB curve, knee at 50% of the configurable 180-300 minute duration with 65% of the dose
  still active there. `linearIob` stays exported and tested as the alternative. An exponential
  curve is a drop-in replacement; nothing else in the engine encodes pharmacokinetics.
- `iobSubtractionPolicy` - how IOB is applied. Default
  `subtractIobFromCorrectionOnly`: `max(0, correction - iob)`. IOB cancels out the correction
  component **only**, never the food component, and never goes below zero.

The engine additionally clamps the policy's return value at zero, so a badly-written
replacement policy cannot produce a negative dose.

**Known consequence, flagged for clinician review:** at or below target the correction is
already 0, so IOB has no effect and the full food bolus is recommended even with several units
still active. This is standard pump behaviour. It is item 1 of the assumptions list in the
package README. The engine surfaces the case as the `BELOW_TARGET_WITH_IOB` warning but does
not alter the dose - see the amendment below.

## Amendment, 2026-10-01

Three changes, none of which alter the decisions above:

1. **Default IOB model is now `bilinearIob`, not `linearIob`.** A straight line decays too fast
   in the first hour relative to published rapid-acting curves, so it under-estimates IOB
   exactly when most of a dose is still unabsorbed - the wrong direction for a stacking guard.
   The bilinear curve retains more insulin at every point inside the duration, so it subtracts
   more from the correction and suggests smaller doses. `linearIob` remains exported and tested
   as the alternative; the `iobModel` seam is unchanged. The trade-off (bilinear retains too
   much *late* in the window) is assumption 6 in the package README.
2. **Typed warnings.** `breakdown.warnings` carries advisory codes that **never change the dose
   number**. The first is `BELOW_TARGET_WITH_IOB`, for the consequence noted above. A warning is
   deliberately not a result variant: the dose is valid and must still be shown, so making it a
   variant would force callers to handle an identical dose twice. Codes are typed so the UI
   cannot invent or misspell one.
3. **The soft cap is evaluated against the unrounded dose.** See the amendment to ADR 0003.

## Consequences

- Positive: works offline; backend compromise or outage cannot change a dose.
- Positive: 100% branch coverage is achievable on the whole engine because it is pure.
- Positive: any field-reported dose is reproducible from its inputs.
- Negative: changing dosing logic requires an app release, not a server deploy. Deliberate -
  dose logic should not be hot-swappable under users.
- Negative: no server-side cross-check of a dose before it is shown.
- Negative: the engine cannot detect a wrong device clock, so staleness is only as reliable as
  the caller's `now`.
