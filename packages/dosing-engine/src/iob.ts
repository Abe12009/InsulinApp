import type { IobModel, IobSubtractionPolicy } from './types';

/**
 * Where the bilinear IOB curve bends, as a fraction of the total duration.
 * 0.5 of a 240-minute duration = a knee at 120 minutes.
 */
export const IOB_KNEE_FRACTION = 0.5;

/** Fraction of the dose still active AT the knee. */
export const IOB_REMAINING_AT_KNEE = 0.65;

const clamp01 = (value: number): number => Math.min(1, Math.max(0, value));

/**
 * DEFAULT MODEL. Bilinear decay: two straight segments on the IOB curve.
 *
 *   1.00 |*--__
 *        |     `*--__                 shallow while insulin is still being absorbed
 *   0.65 |           `*               <- knee at 50% of duration
 *        |              `--__
 *        |                   `--__    steeper once the activity peak has passed
 *   0.00 +------------------------*
 *        0        knee           duration
 *
 *   t <= knee:  remaining = 1 - (1 - REMAINING_AT_KNEE) * (t / knee)
 *   t >  knee:  remaining = REMAINING_AT_KNEE * (1 - (t - knee) / (duration - knee))
 *
 * This retains MORE insulin than `linearIob` at every point strictly inside the duration
 * (e.g. 0.825 vs 0.750 of the dose at 1 h, and 0.650 vs 0.500 at 2 h, on a 4 h duration).
 * More IOB means more is subtracted from the correction, so the suggested dose is smaller:
 * bilinear is the more conservative of the two models for correction dosing.
 *
 * The knee values are tunable engineering assumptions, not fitted to a published curve -
 * see assumption 6 in README.md. For a different shape, write another `IobModel` and pass
 * it as `config.iobModel`; nothing else in the engine encodes insulin pharmacokinetics.
 */
export const bilinearIob: IobModel = (events, now, durationMinutes) => {
  const kneeMinutes = durationMinutes * IOB_KNEE_FRACTION;
  let activeUnits = 0;
  for (const event of events) {
    const elapsedMinutes = (now - event.startedAt) / 60_000;
    const fractionRemaining =
      elapsedMinutes <= kneeMinutes
        ? 1 - (1 - IOB_REMAINING_AT_KNEE) * (elapsedMinutes / kneeMinutes)
        : IOB_REMAINING_AT_KNEE *
          (1 - (elapsedMinutes - kneeMinutes) / (durationMinutes - kneeMinutes));
    activeUnits += event.units * clamp01(fractionRemaining);
  }
  return activeUnits;
};

/**
 * ALTERNATIVE MODEL, kept for comparison and for callers who want the simplest possible
 * curve. Straight-line decay: `units * (1 - elapsed / duration)`, clamped to [0, units].
 *
 * Pass it explicitly: `calculateDose(input, { iobModel: linearIob })`.
 */
export const linearIob: IobModel = (events, now, durationMinutes) => {
  const durationMs = durationMinutes * 60_000;
  let activeUnits = 0;
  for (const event of events) {
    const fractionRemaining = 1 - (now - event.startedAt) / durationMs;
    activeUnits += event.units * clamp01(fractionRemaining);
  }
  return activeUnits;
};

/**
 * THE IOB POLICY. One function, deliberately isolated.
 *
 * IOB cancels out the CORRECTION component only, never the food component, and never
 * drives the correction below zero. This matches mainstream insulin-pump behaviour: food
 * carbs still need covering regardless of how much insulin is already on board.
 *
 * Consequence a clinician must sign off on: when glucose is at or below target the
 * correction is already 0, so IOB has no effect at all and the full food bolus stands.
 * The engine flags that case with the `BELOW_TARGET_WITH_IOB` warning but does not change
 * the number. See docs/adr/0002 and assumption 1 in README.md.
 *
 * To change the policy, pass `config.iobSubtractionPolicy`.
 */
export const subtractIobFromCorrectionOnly: IobSubtractionPolicy = (correctionUnits, iobUnits) =>
  Math.max(0, correctionUnits - iobUnits);
