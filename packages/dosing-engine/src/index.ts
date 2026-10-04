/**
 * InsuliScan dosing engine.
 *
 * PROTOTYPE - synthetic data only. NOT VALIDATED FOR REAL INSULIN DOSING.
 *
 * Pure: no I/O, no network, no randomness, no clock reads. `now` is always an argument.
 * Never throws for an expected condition - every expected condition is a typed result.
 *
 * DEVICE CLOCK: `now` is trusted completely. The engine cannot tell a correct clock from a
 * wrong one, so the 15-minute staleness check is only as reliable as the `now` the caller
 * supplies. Supplying a trusted time source is the mobile layer's job - see the "Device
 * clock" section of README.md.
 */
import { bilinearIob, subtractIobFromCorrectionOnly } from './iob';
import type {
  Breakdown,
  DoseConfig,
  DoseInput,
  DoseResult,
  HypoProtocol,
  PenIncrement,
  ReasonCode,
  WarningCode,
} from './types';

export * from './types';
export {
  IOB_KNEE_FRACTION,
  IOB_REMAINING_AT_KNEE,
  bilinearIob,
  linearIob,
  subtractIobFromCorrectionOnly,
} from './iob';

/** Below this glucose (mg/dL) the engine refuses to show any dose. */
export const HYPO_THRESHOLD_MGDL = 70;
/** A reading older than this many minutes cannot be dosed on. */
export const MAX_READING_AGE_MINUTES = 15;
/**
 * Above this many units the result requires an explicit hard confirmation. Evaluated
 * against the UNROUNDED final dose, so pen rounding can never round a dose under the cap.
 */
export const SOFT_CAP_UNITS = 15;
export const DEFAULT_IOB_DURATION_MINUTES = 240;

/** Plausibility bounds. Outside these, inputs are refused rather than clamped. */
export const LIMITS = {
  /** Upper bound catches decimal slips (60 -> 600). A whole pizza is around 300 g. */
  carbsGrams: [0, 400],
  glucoseMgDl: [20, 600],
  icrGramsPerUnit: [1, 150],
  isfMgDlPerUnit: [5, 300],
  targetGlucoseMgDl: [70, 180],
  activityReductionPercent: [0, 50],
  iobDurationMinutes: [180, 300],
} as const;

/** Float dust tolerance, used only for exact-tie detection when rounding. */
const EPSILON = 1e-9;

const MS_PER_MINUTE = 60_000;

const NUMERIC_FIELDS = [
  'carbsGrams',
  'currentGlucose',
  'glucoseTimestamp',
  'now',
  'icr',
  'isf',
  'targetGlucose',
  'penIncrement',
] as const;

const HYPO_PROTOCOL: HypoProtocol = {
  fastCarbsGrams: 15,
  retestInMinutes: 15,
  instruction:
    'Low glucose. Take 15 g of fast-acting carbohydrate, wait 15 minutes, then retest. ' +
    'Do not take insulin. Follow the hypoglycaemia plan agreed with your clinician.',
};

const refused = (reason: ReasonCode, detail: string): DoseResult => ({
  kind: 'REFUSED',
  reason,
  detail,
});

const inRange = (value: number, low: number, high: number): boolean =>
  value >= low && value <= high;

/**
 * Rounds to the pen increment. Normal rounding, except an exact tie rounds DOWN
 * (the conservative direction for insulin). EPSILON keeps float dust from reading a
 * true tie as "just above" the tie.
 */
export const roundToIncrement = (doseUnits: number, increment: PenIncrement): number => {
  const steps = doseUnits / increment;
  const floorSteps = Math.floor(steps);
  const fraction = steps - floorSteps;
  return (fraction - 0.5 > EPSILON ? floorSteps + 1 : floorSteps) * increment;
};

/**
 * Deterministic bolus suggestion.
 *
 * Gate order is deliberate (see docs/adr/0002):
 *   1. implausible inputs     -> REFUSED  (garbage in, nothing out - not even a lockout)
 *   2. glucose < 70           -> LOCKOUT  (a stale low is still a low: treat it)
 *   3. stale / future reading -> REFUSED
 *   4. carbs not confirmed    -> REFUSED
 */
export function calculateDose(input: DoseInput, config: DoseConfig = {}): DoseResult {
  for (const field of NUMERIC_FIELDS) {
    if (!Number.isFinite(input[field])) {
      return refused('NON_FINITE_INPUT', `${field} must be a finite number`);
    }
  }

  const activityReductionPercent = input.activityReductionPercent ?? 0;
  if (!Number.isFinite(activityReductionPercent)) {
    return refused('NON_FINITE_INPUT', 'activityReductionPercent must be a finite number');
  }

  // Two codes rather than one range check: the UI needs to say different things about a
  // negative number and about a decimal slip.
  if (input.carbsGrams < 0) {
    return refused('CARBS_NEGATIVE', 'carbsGrams must be >= 0');
  }
  if (input.carbsGrams > LIMITS.carbsGrams[1]) {
    return refused('CARBS_IMPLAUSIBLY_LARGE', 'carbsGrams must be <= 400 g');
  }
  if (!inRange(input.currentGlucose, ...LIMITS.glucoseMgDl)) {
    return refused('GLUCOSE_OUT_OF_RANGE', 'currentGlucose must be 20-600 mg/dL');
  }
  if (!inRange(input.icr, ...LIMITS.icrGramsPerUnit)) {
    return refused('ICR_OUT_OF_RANGE', 'icr must be 1-150 g/U');
  }
  if (!inRange(input.isf, ...LIMITS.isfMgDlPerUnit)) {
    return refused('ISF_OUT_OF_RANGE', 'isf must be 5-300 mg/dL per unit');
  }
  if (!inRange(input.targetGlucose, ...LIMITS.targetGlucoseMgDl)) {
    return refused('TARGET_OUT_OF_RANGE', 'targetGlucose must be 70-180 mg/dL');
  }
  if (!inRange(activityReductionPercent, ...LIMITS.activityReductionPercent)) {
    return refused('ACTIVITY_REDUCTION_OUT_OF_RANGE', 'activityReductionPercent must be 0-50');
  }
  if (input.penIncrement !== 0.5 && input.penIncrement !== 1) {
    return refused('PEN_INCREMENT_UNSUPPORTED', 'penIncrement must be 0.5 or 1');
  }

  const iobDurationMinutes = config.iobDurationMinutes ?? DEFAULT_IOB_DURATION_MINUTES;
  if (!inRange(iobDurationMinutes, ...LIMITS.iobDurationMinutes)) {
    return refused('IOB_DURATION_OUT_OF_RANGE', 'iobDurationMinutes must be 180-300');
  }

  const invalidEvent = input.activeInsulinEvents.find(
    (event) =>
      !(Number.isFinite(event.units) && event.units > 0) ||
      !Number.isFinite(event.startedAt) ||
      event.startedAt > input.now,
  );
  if (invalidEvent) {
    return refused(
      'INSULIN_EVENT_INVALID',
      'each activeInsulinEvent needs finite units > 0 and startedAt <= now',
    );
  }

  if (input.currentGlucose < HYPO_THRESHOLD_MGDL) {
    return { kind: 'LOCKOUT', reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD', protocol: HYPO_PROTOCOL };
  }

  const glucoseAgeMinutes = (input.now - input.glucoseTimestamp) / MS_PER_MINUTE;
  if (glucoseAgeMinutes < 0) {
    return refused('GLUCOSE_TIMESTAMP_IN_FUTURE', 'glucoseTimestamp is after now');
  }
  if (glucoseAgeMinutes > MAX_READING_AGE_MINUTES) {
    return refused('GLUCOSE_READING_STALE', 'glucose reading is older than 15 minutes');
  }

  if (!input.carbsUserConfirmed) {
    return refused('CARBS_NOT_USER_CONFIRMED', 'carbs must be confirmed by the user');
  }

  const foodBolusUnits = input.carbsGrams / input.icr;

  const glucoseAboveTarget = input.currentGlucose > input.targetGlucose;
  const iobPolicy = config.iobPolicy ?? 'correction-only';
  const reduceTotal = iobPolicy === 'reduce-total';

  // Under 'reduce-total' the correction is SIGNED, so a glucose below target contributes a negative
  // that reduces the meal dose. Under the default it is clamped to 0 below target, which is why IOB
  // has no effect there and the full food bolus stands.
  const correctionBolusUnits =
    glucoseAboveTarget || reduceTotal
      ? (input.currentGlucose - input.targetGlucose) / input.isf
      : 0;

  const iobModel = config.iobModel ?? bilinearIob;
  const iobUnits = iobModel(input.activeInsulinEvents, input.now, iobDurationMinutes);

  let correctionAfterIobUnits: number;
  if (reduceTotal) {
    // No clamp here: the floor moves to the total below. `iobSubtractionPolicy` is deliberately not
    // consulted - the default one clamps at zero internally, which would defeat this policy
    // entirely, and composing the two knobs would multiply the state space for no benefit.
    correctionAfterIobUnits = correctionBolusUnits - iobUnits;
  } else {
    const iobSubtractionPolicy = config.iobSubtractionPolicy ?? subtractIobFromCorrectionOnly;
    // Math.max also guards against a swapped-in policy returning a negative.
    correctionAfterIobUnits = Math.max(0, iobSubtractionPolicy(correctionBolusUnits, iobUnits));
  }

  const uncappedSubtotalUnits = foodBolusUnits + correctionAfterIobUnits;
  const subtotalUnits = reduceTotal ? Math.max(0, uncappedSubtotalUnits) : uncappedSubtotalUnits;
  const activityReductionUnits = subtotalUnits * (activityReductionPercent / 100);
  const preRoundingTotalUnits = subtotalUnits - activityReductionUnits;
  const totalUnits = roundToIncrement(preRoundingTotalUnits, input.penIncrement);

  // Advisory only - warnings never change the dose number.
  const warnings: WarningCode[] = [];
  if (input.currentGlucose < input.targetGlucose && iobUnits > 0) {
    warnings.push('BELOW_TARGET_WITH_IOB');
  }

  const breakdown: Breakdown = {
    foodBolusUnits,
    correctionBolusUnits,
    glucoseAboveTarget,
    iobUnits,
    iobDurationMinutes,
    correctionAfterIobUnits,
    iobSubtractedUnits: correctionBolusUnits - correctionAfterIobUnits,
    subtotalUnits,
    // Only under 'reduce-total', so the default breakdown keeps its exact shape.
    ...(reduceTotal ? { belowZeroFloorUnits: subtotalUnits - uncappedSubtotalUnits } : {}),
    activityReductionPercent,
    activityReductionUnits,
    preRoundingTotalUnits,
    penIncrementUnits: input.penIncrement,
    roundingAdjustmentUnits: totalUnits - preRoundingTotalUnits,
    totalUnits,
    glucoseAgeMinutes,
    warnings,
  };

  // Against the UNROUNDED dose: rounding down must never sneak a dose under the cap.
  if (preRoundingTotalUnits > SOFT_CAP_UNITS) {
    return {
      kind: 'REQUIRES_HARD_CONFIRMATION',
      reason: 'DOSE_EXCEEDS_SOFT_CAP',
      softCapUnits: SOFT_CAP_UNITS,
      doseUnits: totalUnits,
      breakdown,
    };
  }

  return { kind: 'RECOMMENDATION', doseUnits: totalUnits, breakdown };
}
