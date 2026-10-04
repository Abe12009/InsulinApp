/**
 * Types for the InsuliScan dosing engine.
 *
 * PROTOTYPE ONLY - synthetic data, not validated for real insulin dosing.
 *
 * All timestamps are epoch milliseconds passed in by the caller. The engine never
 * reads a clock, so a given input always produces the same output.
 */

/** A past insulin delivery still potentially acting on the body. */
export interface InsulinEvent {
  /** Units delivered. Must be finite and > 0. */
  readonly units: number;
  /** Epoch ms when the dose was delivered. Must be <= `now`. */
  readonly startedAt: number;
}

/** Supported insulin-pen dial increments, in units. */
export type PenIncrement = 0.5 | 1;

export interface DoseInput {
  /** Grams of carbohydrate the user is about to eat. */
  readonly carbsGrams: number;
  /** True only when a human has reviewed and confirmed the carb number. */
  readonly carbsUserConfirmed: boolean;
  /** Blood glucose in mg/dL. */
  readonly currentGlucose: number;
  /** Epoch ms the glucose reading was taken. */
  readonly glucoseTimestamp: number;
  /** Epoch ms "now", supplied by the caller. */
  readonly now: number;
  /** Insulin-to-carb ratio, grams of carb covered by one unit. */
  readonly icr: number;
  /** Insulin sensitivity factor, mg/dL drop per unit. */
  readonly isf: number;
  /** Target glucose in mg/dL. */
  readonly targetGlucose: number;
  /** Insulin already on board. */
  readonly activeInsulinEvents: readonly InsulinEvent[];
  readonly penIncrement: PenIncrement;
  /** Optional reduction for exercise, 0-50 (%). Defaults to 0. */
  readonly activityReductionPercent?: number | undefined;
}

/**
 * How insulin-on-board is applied. Swap either half to change policy;
 * see `src/iob.ts` and docs/adr/0002.
 */
export interface DoseConfig {
  /** Duration of insulin action in minutes. Must be 180-300. */
  readonly iobDurationMinutes?: number | undefined;
  /**
   * Which dose component IOB is allowed to reduce. Defaults to `'correction-only'`.
   *
   * THE most consequential clinical choice in this engine; see "IOB policy" in README.md for both
   * policies worked through on the same numbers, and `IobPolicy` below for the semantics.
   */
  readonly iobPolicy?: IobPolicy | undefined;
  /**
   * Decides how much of the correction component IOB cancels out.
   *
   * IGNORED when `iobPolicy` is `'reduce-total'` - see `IobPolicy`.
   */
  readonly iobSubtractionPolicy?: IobSubtractionPolicy | undefined;
  /** Computes units still active at `now`. */
  readonly iobModel?: IobModel | undefined;
}

/**
 * Which dose component insulin-on-board may reduce.
 *
 * - `'correction-only'` (DEFAULT, unchanged behaviour): IOB cancels the correction component only,
 *   floored at zero, and never touches the food bolus. Below target the correction is already 0, so
 *   IOB has no effect at all and the full food bolus stands - flagged by `BELOW_TARGET_WITH_IOB` but
 *   not changed.
 * - `'reduce-total'` (ALTERNATIVE, not default): the correction is taken SIGNED, so below target it is
 *   negative, IOB is subtracted without clamping, and the resulting total is floored at zero. A low
 *   glucose and insulin already on board therefore both reduce the meal dose, potentially to nothing.
 *
 * Note `'reduce-total'` also changes behaviour ABOVE target: whenever IOB exceeds the correction the
 * remainder eats into the food bolus. It is not a below-target-only switch, which is why it is named
 * for the component it reduces.
 *
 * Neither is clinically validated. Which one is right is assumption 16 in README.md.
 */
export type IobPolicy = 'correction-only' | 'reduce-total';

export type IobModel = (
  events: readonly InsulinEvent[],
  now: number,
  durationMinutes: number,
) => number;

/** Returns the correction component after IOB has been applied. Must never return < 0. */
export type IobSubtractionPolicy = (correctionUnits: number, iobUnits: number) => number;

/**
 * Advisory flags on an otherwise valid dose. A warning NEVER changes the dose number -
 * it is information for the UI to surface to the user.
 */
export type WarningCode =
  /**
   * Glucose is below target and insulin is still active. The correction component is
   * already zero, so IOB reduces nothing and the full food bolus is being recommended.
   * See assumption 1 in README.md.
   */
  'BELOW_TARGET_WITH_IOB';

export type ReasonCode =
  /** A numeric input was NaN or Infinity. */
  | 'NON_FINITE_INPUT'
  | 'CARBS_NEGATIVE'
  /** Carbs above the plausible ceiling - almost always a decimal slip (60 typed as 600). */
  | 'CARBS_IMPLAUSIBLY_LARGE'
  | 'GLUCOSE_OUT_OF_RANGE'
  | 'ICR_OUT_OF_RANGE'
  | 'ISF_OUT_OF_RANGE'
  | 'TARGET_OUT_OF_RANGE'
  | 'ACTIVITY_REDUCTION_OUT_OF_RANGE'
  | 'PEN_INCREMENT_UNSUPPORTED'
  | 'IOB_DURATION_OUT_OF_RANGE'
  | 'INSULIN_EVENT_INVALID'
  | 'GLUCOSE_TIMESTAMP_IN_FUTURE'
  | 'GLUCOSE_READING_STALE'
  | 'CARBS_NOT_USER_CONFIRMED';

/** Every intermediate value, so the UI can show its work. */
export interface Breakdown {
  readonly foodBolusUnits: number;
  /** (glucose - target) / ISF, before IOB. Zero when glucose <= target. */
  readonly correctionBolusUnits: number;
  readonly glucoseAboveTarget: boolean;
  readonly iobUnits: number;
  readonly iobDurationMinutes: number;
  /** Correction after the IOB policy ran. */
  readonly correctionAfterIobUnits: number;
  /** correctionBolusUnits - correctionAfterIobUnits. Never negative. */
  readonly iobSubtractedUnits: number;
  /** food + correctionAfterIob, before activity reduction. Floored at zero under `'reduce-total'`. */
  readonly subtotalUnits: number;
  /**
   * How many units the zero floor removed. Present ONLY under `iobPolicy: 'reduce-total'`, where the
   * floor is applied to the total rather than to the correction, so `subtotalUnits` can differ from
   * `foodBolusUnits + correctionAfterIobUnits` and the difference has to be auditable.
   *
   * Absent under the default policy, so the default breakdown is unchanged.
   */
  readonly belowZeroFloorUnits?: number;
  readonly activityReductionPercent: number;
  readonly activityReductionUnits: number;
  /** The final dose before pen rounding. The 15 U soft cap is evaluated against THIS. */
  readonly preRoundingTotalUnits: number;
  readonly penIncrementUnits: number;
  /** totalUnits - preRoundingTotalUnits. Negative when rounded down. */
  readonly roundingAdjustmentUnits: number;
  readonly totalUnits: number;
  /** Derived purely from the caller-supplied `now`. A wrong device clock skews it. */
  readonly glucoseAgeMinutes: number;
  /** Advisory flags. Never affect the dose number. Empty when there is nothing to flag. */
  readonly warnings: readonly WarningCode[];
}

export interface HypoProtocol {
  readonly fastCarbsGrams: 15;
  readonly retestInMinutes: 15;
  readonly instruction: string;
}

/**
 * Note the shape: LOCKOUT and REFUSED carry no dose field at all, so a UI cannot
 * render a number for them even by accident.
 */
export type DoseResult =
  | { readonly kind: 'RECOMMENDATION'; readonly doseUnits: number; readonly breakdown: Breakdown }
  | {
      readonly kind: 'REQUIRES_HARD_CONFIRMATION';
      readonly reason: 'DOSE_EXCEEDS_SOFT_CAP';
      readonly softCapUnits: number;
      readonly doseUnits: number;
      readonly breakdown: Breakdown;
    }
  | {
      readonly kind: 'LOCKOUT';
      readonly reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD';
      readonly protocol: HypoProtocol;
    }
  | { readonly kind: 'REFUSED'; readonly reason: ReasonCode; readonly detail: string };
