/**
 * Plain-language text for every machine code the engine can return.
 *
 * A reason code with no message would surface to the user as a raw enum, so the mapping is
 * exhaustive by type: `Record<ReasonCode, …>` fails to compile the moment the engine adds a
 * code, and a test asserts every entry has both a title and a fix.
 *
 * Every refusal says what to DO, not just what went wrong. "GLUCOSE_READING_STALE" is useless
 * to someone holding a pen; "take a fresh reading" is not.
 */
import type { ReasonCode, WarningCode } from '@insuliscan/dosing-engine';

export const PROTOTYPE_BANNER = 'Prototype - not for real dosing';

export interface Explanation {
  title: string;
  fix: string;
}

export const REFUSAL_COPY: Record<ReasonCode, Explanation> = {
  NON_FINITE_INPUT: {
    title: 'One of the numbers could not be read.',
    fix: 'Go back and re-enter it using digits only.',
  },
  CARBS_NEGATIVE: {
    title: 'Carbs cannot be a negative number.',
    fix: 'Go back and enter the grams of carbohydrate as a positive number.',
  },
  CARBS_IMPLAUSIBLY_LARGE: {
    title: 'That is far more carbohydrate than a single meal.',
    fix: 'Check for a typing slip - 600 instead of 60, say - and enter it again.',
  },
  GLUCOSE_OUT_OF_RANGE: {
    title: 'That glucose reading is outside the range this app will work with.',
    fix: 'Check the meter and enter the reading again. If it is really that high or low, follow your clinician plan instead of this app.',
  },
  ICR_OUT_OF_RANGE: {
    title: 'The carb ratio in your settings is outside a usable range.',
    fix: 'Open settings and check the carb ratio with your clinician before continuing.',
  },
  ISF_OUT_OF_RANGE: {
    title: 'The correction factor in your settings is outside a usable range.',
    fix: 'Open settings and check the correction factor with your clinician before continuing.',
  },
  TARGET_OUT_OF_RANGE: {
    title: 'The target glucose in your settings is outside a usable range.',
    fix: 'Open settings and set a target between 70 and 180 mg/dL.',
  },
  ACTIVITY_REDUCTION_OUT_OF_RANGE: {
    title: 'The activity reduction is outside the allowed range.',
    fix: 'Set an activity reduction between 0% and 50%.',
  },
  PEN_INCREMENT_UNSUPPORTED: {
    title: 'That pen step size is not supported.',
    fix: 'Open settings and choose a pen that doses in half-unit or whole-unit steps.',
  },
  IOB_DURATION_OUT_OF_RANGE: {
    title: 'The insulin duration in your settings is outside a usable range.',
    fix: 'Open settings and set an insulin duration between 3 and 5 hours.',
  },
  INSULIN_EVENT_INVALID: {
    title: 'One of your logged injections does not make sense.',
    fix: 'A logged injection has a bad dose or a time in the future. Check your injection log.',
  },
  GLUCOSE_TIMESTAMP_IN_FUTURE: {
    title: 'The reading is timestamped in the future.',
    fix: 'Your device clock may be wrong. Take a fresh reading and say when it was taken.',
  },
  GLUCOSE_READING_STALE: {
    title: 'That reading is more than 15 minutes old.',
    fix: 'Take a fresh reading - your glucose may have moved since then.',
  },
  CARBS_NOT_USER_CONFIRMED: {
    title: 'The carbs were not confirmed.',
    fix: 'Go back and confirm the carb amount before a dose can be suggested.',
  },
};

export const WARNING_COPY: Record<WarningCode, Explanation> = {
  BELOW_TARGET_WITH_IOB: {
    title: 'Your glucose is below target and you still have insulin working.',
    fix: 'The meal dose below has NOT been reduced for that insulin. Consider eating first, and check with your clinician how to handle this.',
  },
};

/** Labels for the breakdown, so the UI shows its work in words rather than field names. */
export const BREAKDOWN_LABELS = {
  foodBolusUnits: 'For the carbs',
  correctionBolusUnits: 'To correct glucose',
  iobUnits: 'Insulin still working',
  iobSubtractedUnits: 'Subtracted for insulin on board',
  correctionAfterIobUnits: 'Correction after that',
  subtotalUnits: 'Subtotal',
  activityReductionUnits: 'Reduced for activity',
  preRoundingTotalUnits: 'Before rounding',
  roundingAdjustmentUnits: 'Rounding to your pen',
  totalUnits: 'Total',
} as const;
