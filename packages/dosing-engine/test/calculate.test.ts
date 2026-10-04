import { describe, expect, it } from 'vitest';
import {
  DEFAULT_IOB_DURATION_MINUTES,
  bilinearIob,
  calculateDose,
  linearIob,
  roundToIncrement,
} from '../src/index';
import type {
  DoseInput,
  DoseResult,
  InsulinEvent,
  PenIncrement,
  ReasonCode,
  WarningCode,
} from '../src/types';

/** Fixed epoch ms. The engine never reads a clock, so every test is deterministic. */
const T0 = Date.UTC(2026, 0, 1, 12, 0, 0);
const MIN = 60_000;

/**
 * Baseline valid input: food 60/10 = 6.0 U, correction (120-110)/50 = 0.2 U,
 * no IOB, no activity reduction -> 6.2 U pre-rounding -> 6.0 U at 0.5 increments.
 */
const input = (over: Partial<DoseInput> = {}): DoseInput => ({
  carbsGrams: 60,
  carbsUserConfirmed: true,
  currentGlucose: 120,
  glucoseTimestamp: T0,
  now: T0,
  icr: 10,
  isf: 50,
  targetGlucose: 110,
  activeInsulinEvents: [],
  penIncrement: 0.5,
  ...over,
});

const dose = (result: DoseResult): number => {
  if (result.kind === 'RECOMMENDATION' || result.kind === 'REQUIRES_HARD_CONFIRMATION') {
    return result.doseUnits;
  }
  throw new Error(`expected a dose, got ${result.kind}`);
};

// ---------------------------------------------------------------------------
// R1 - hypoglycaemia lockout
// ---------------------------------------------------------------------------
describe('R1 hypo lockout', () => {
  it.each([
    ['69 mg/dL locks out', 69, 'LOCKOUT'],
    ['70 mg/dL does not lock out', 70, 'RECOMMENDATION'],
    ['71 mg/dL does not lock out', 71, 'RECOMMENDATION'],
  ] as const)('%s', (_name, currentGlucose, kind) => {
    expect(calculateDose(input({ currentGlucose })).kind).toBe(kind);
  });

  it('returns the hypo protocol and no dose field at all', () => {
    const result = calculateDose(input({ currentGlucose: 50 }));
    expect(result).toStrictEqual({
      kind: 'LOCKOUT',
      reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD',
      protocol: {
        fastCarbsGrams: 15,
        retestInMinutes: 15,
        instruction: expect.stringContaining('15 g of fast-acting carbohydrate'),
      },
    });
    expect(result).not.toHaveProperty('doseUnits');
    expect(result).not.toHaveProperty('breakdown');
  });

  it('a stale low still locks out rather than asking for a fresh reading', () => {
    const result = calculateDose(input({ currentGlucose: 58, glucoseTimestamp: T0 - 20 * MIN }));
    expect(result.kind).toBe('LOCKOUT');
  });

  it('an implausible low is refused, not locked out', () => {
    expect(calculateDose(input({ currentGlucose: 19 }))).toMatchObject({
      kind: 'REFUSED',
      reason: 'GLUCOSE_OUT_OF_RANGE',
    });
  });
});

// ---------------------------------------------------------------------------
// R2 - stale glucose reading
// ---------------------------------------------------------------------------
describe('R2 reading freshness', () => {
  it.each([
    ['14:59 old is fresh enough', 14 * MIN + 59_000, 'RECOMMENDATION'],
    ['exactly 15:00 old is still allowed', 15 * MIN, 'RECOMMENDATION'],
    ['15:01 old is refused', 15 * MIN + 1_000, 'REFUSED'],
    ['60:00 old is refused', 60 * MIN, 'REFUSED'],
  ] as const)('%s', (_name, ageMs, kind) => {
    const result = calculateDose(input({ glucoseTimestamp: T0 - ageMs }));
    expect(result.kind).toBe(kind);
    if (result.kind === 'REFUSED') {
      expect(result.reason).toBe('GLUCOSE_READING_STALE');
    }
  });

  it('refuses a reading timestamped in the future', () => {
    expect(calculateDose(input({ glucoseTimestamp: T0 + 1 }))).toMatchObject({
      kind: 'REFUSED',
      reason: 'GLUCOSE_TIMESTAMP_IN_FUTURE',
    });
  });
});

// ---------------------------------------------------------------------------
// R3 - carbs must be human-confirmed
// ---------------------------------------------------------------------------
describe('R3 user-confirmed carbs', () => {
  it('refuses unconfirmed carbs', () => {
    expect(calculateDose(input({ carbsUserConfirmed: false }))).toMatchObject({
      kind: 'REFUSED',
      reason: 'CARBS_NOT_USER_CONFIRMED',
    });
  });

  it('accepts confirmed carbs', () => {
    expect(calculateDose(input({ carbsUserConfirmed: true })).kind).toBe('RECOMMENDATION');
  });
});

// ---------------------------------------------------------------------------
// R4 - implausible inputs, one reason code each, both sides of every bound
// ---------------------------------------------------------------------------
describe('R4 implausible inputs', () => {
  it.each<[string, Partial<DoseInput>, ReasonCode]>([
    ['carbs NaN', { carbsGrams: Number.NaN }, 'NON_FINITE_INPUT'],
    ['carbs Infinity', { carbsGrams: Number.POSITIVE_INFINITY }, 'NON_FINITE_INPUT'],
    ['glucose NaN', { currentGlucose: Number.NaN }, 'NON_FINITE_INPUT'],
    ['timestamp NaN', { glucoseTimestamp: Number.NaN }, 'NON_FINITE_INPUT'],
    ['now NaN', { now: Number.NaN }, 'NON_FINITE_INPUT'],
    ['icr NaN', { icr: Number.NaN }, 'NON_FINITE_INPUT'],
    ['isf NaN', { isf: Number.NaN }, 'NON_FINITE_INPUT'],
    ['target NaN', { targetGlucose: Number.NaN }, 'NON_FINITE_INPUT'],
    ['penIncrement NaN', { penIncrement: Number.NaN as PenIncrement }, 'NON_FINITE_INPUT'],
    ['activity NaN', { activityReductionPercent: Number.NaN }, 'NON_FINITE_INPUT'],
    ['carbs negative', { carbsGrams: -1 }, 'CARBS_NEGATIVE'],
    ['carbs 400.1 (just over the ceiling)', { carbsGrams: 400.1 }, 'CARBS_IMPLAUSIBLY_LARGE'],
    ['carbs 401', { carbsGrams: 401 }, 'CARBS_IMPLAUSIBLY_LARGE'],
    // the slip this bound exists for: 60 g typed as 600 g
    ['carbs 600 (a decimal slip)', { carbsGrams: 600 }, 'CARBS_IMPLAUSIBLY_LARGE'],
    ['glucose 19 (below 20)', { currentGlucose: 19 }, 'GLUCOSE_OUT_OF_RANGE'],
    ['glucose 601 (above 600)', { currentGlucose: 601 }, 'GLUCOSE_OUT_OF_RANGE'],
    ['icr 0.9 (below 1)', { icr: 0.9 }, 'ICR_OUT_OF_RANGE'],
    ['icr 151 (above 150)', { icr: 151 }, 'ICR_OUT_OF_RANGE'],
    ['icr negative', { icr: -10 }, 'ICR_OUT_OF_RANGE'],
    ['isf 4.9 (below 5)', { isf: 4.9 }, 'ISF_OUT_OF_RANGE'],
    ['isf 301 (above 300)', { isf: 301 }, 'ISF_OUT_OF_RANGE'],
    ['target 69 (below 70)', { targetGlucose: 69 }, 'TARGET_OUT_OF_RANGE'],
    ['target 181 (above 180)', { targetGlucose: 181 }, 'TARGET_OUT_OF_RANGE'],
    ['activity -1', { activityReductionPercent: -1 }, 'ACTIVITY_REDUCTION_OUT_OF_RANGE'],
    ['activity 51', { activityReductionPercent: 51 }, 'ACTIVITY_REDUCTION_OUT_OF_RANGE'],
    ['pen increment 2', { penIncrement: 2 as PenIncrement }, 'PEN_INCREMENT_UNSUPPORTED'],
    ['pen increment 0.1', { penIncrement: 0.1 as PenIncrement }, 'PEN_INCREMENT_UNSUPPORTED'],
    [
      'insulin event with NaN units',
      { activeInsulinEvents: [{ units: Number.NaN, startedAt: T0 }] },
      'INSULIN_EVENT_INVALID',
    ],
    [
      'insulin event with zero units',
      { activeInsulinEvents: [{ units: 0, startedAt: T0 }] },
      'INSULIN_EVENT_INVALID',
    ],
    [
      'insulin event with negative units',
      { activeInsulinEvents: [{ units: -2, startedAt: T0 }] },
      'INSULIN_EVENT_INVALID',
    ],
    [
      'insulin event with NaN startedAt',
      { activeInsulinEvents: [{ units: 2, startedAt: Number.NaN }] },
      'INSULIN_EVENT_INVALID',
    ],
    [
      'insulin event starting after now',
      { activeInsulinEvents: [{ units: 2, startedAt: T0 + 1 }] },
      'INSULIN_EVENT_INVALID',
    ],
    [
      'one bad event among good ones',
      {
        activeInsulinEvents: [
          { units: 2, startedAt: T0 - 60 * MIN },
          { units: -1, startedAt: T0 - 30 * MIN },
        ],
      },
      'INSULIN_EVENT_INVALID',
    ],
  ])('refuses %s', (_name, over, reason) => {
    const result = calculateDose(input(over));
    expect(result).toMatchObject({ kind: 'REFUSED', reason });
    expect(result).not.toHaveProperty('doseUnits');
  });

  it.each([
    ['below the minimum', 179],
    ['above the maximum', 301],
  ])('refuses an IOB duration %s', (_name, iobDurationMinutes) => {
    expect(calculateDose(input(), { iobDurationMinutes })).toMatchObject({
      kind: 'REFUSED',
      reason: 'IOB_DURATION_OUT_OF_RANGE',
    });
  });

  it.each([180, 240, 300])('accepts an IOB duration of %i minutes', (iobDurationMinutes) => {
    expect(calculateDose(input(), { iobDurationMinutes }).kind).toBe('RECOMMENDATION');
  });

  it('accepts valid insulin events', () => {
    const result = calculateDose(
      input({ activeInsulinEvents: [{ units: 1, startedAt: T0 - 60 * MIN }] }),
    );
    expect(result.kind).toBe('RECOMMENDATION');
  });
});

// ---------------------------------------------------------------------------
// R5 - food and correction formulas
// ---------------------------------------------------------------------------
describe('R5 food and correction', () => {
  it.each([0, 0.5, 399.9, 400])('accepts %f g of carbs', (carbsGrams) => {
    const result = calculateDose(input({ carbsGrams, icr: 150, currentGlucose: 110 }));
    expect(result.kind).toBe('RECOMMENDATION');
  });

  it('the carb ceiling is inclusive at exactly 400 g', () => {
    expect(calculateDose(input({ carbsGrams: 400, icr: 150, currentGlucose: 110 })).kind).toBe(
      'RECOMMENDATION',
    );
    expect(calculateDose(input({ carbsGrams: 400.01 }))).toMatchObject({
      kind: 'REFUSED',
      reason: 'CARBS_IMPLAUSIBLY_LARGE',
    });
  });

  it('food bolus is carbs / ICR', () => {
    const result = calculateDose(
      input({ carbsGrams: 75, icr: 15, currentGlucose: 110, penIncrement: 0.5 }),
    );
    expect(dose(result)).toBe(5);
  });

  it('correction is (glucose - target) / ISF when above target', () => {
    const result = calculateDose(
      input({ carbsGrams: 0, currentGlucose: 250, targetGlucose: 100, isf: 50 }),
    );
    expect(dose(result)).toBe(3);
  });

  it.each([
    ['at target, correction is zero', 110, 0],
    ['below target, correction is zero - never negative', 80, 0],
  ] as const)('%s', (_name, currentGlucose, expected) => {
    const result = calculateDose(input({ carbsGrams: 0, currentGlucose, targetGlucose: 110 }));
    expect(dose(result)).toBe(expected);
    const breakdown = result.kind === 'RECOMMENDATION' ? result.breakdown : undefined;
    expect(breakdown?.correctionBolusUnits).toBe(expected);
    expect(breakdown?.glucoseAboveTarget).toBe(false);
  });

  it('below target, IOB does not reduce the food bolus (standard pump behaviour)', () => {
    const result = calculateDose(
      input({
        carbsGrams: 60,
        icr: 15,
        currentGlucose: 75,
        targetGlucose: 110,
        activeInsulinEvents: [{ units: 4, startedAt: T0 }],
      }),
    );
    expect(dose(result)).toBe(4);
  });
});

// ---------------------------------------------------------------------------
// R6 - insulin on board
// ---------------------------------------------------------------------------
describe('R6 insulin on board', () => {
  /** correction = (300-100)/50 = 4.0 U, no food, so the dose IS the post-IOB correction. */
  const correctionOnly = (over: Partial<DoseInput> = {}) =>
    input({ carbsGrams: 0, currentGlucose: 300, targetGlucose: 100, isf: 50, ...over });

  // Default bilinear curve on a 240-minute duration: knee at 120 min, 65% remaining there.
  it.each([
    ['at 0 minutes elapsed the whole dose is active', 0, 4, 0],
    ['at 60 minutes, 82.5% is still active (first segment)', 60, 3.3, 0.5],
    ['at the knee, 65% is still active', 120, 2.6, 1.5],
    ['at 180 minutes, 32.5% is still active (second segment)', 180, 1.3, 2.5],
    ['at exactly the full duration none is active', 240, 0, 4],
    ['past the full duration none is active', 300, 0, 4],
  ])('%s', (_name, elapsedMinutes, expectedIob, expectedDose) => {
    const result = calculateDose(
      correctionOnly({ activeInsulinEvents: [{ units: 4, startedAt: T0 - elapsedMinutes * MIN }] }),
    );
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    expect(result.breakdown.iobUnits).toBeCloseTo(expectedIob, 10);
    expect(result.doseUnits).toBe(expectedDose);
  });

  it.each([
    ['1 hour', 60, 3.3, 3],
    ['2 hours', 120, 2.6, 2],
    ['3 hours', 180, 1.3, 1],
  ])('retains more IOB than the linear model at %s', (_name, elapsed, bilinear, linear) => {
    const events = [{ units: 4, startedAt: T0 - elapsed * MIN }];
    expect(bilinearIob(events, T0, 240)).toBeCloseTo(bilinear, 10);
    expect(linearIob(events, T0, 240)).toBeCloseTo(linear, 10);
    expect(bilinearIob(events, T0, 240)).toBeGreaterThan(linearIob(events, T0, 240));
  });

  it('sums multiple events', () => {
    const events = [
      { units: 4, startedAt: T0 - 120 * MIN },
      { units: 3, startedAt: T0 - 60 * MIN },
    ];
    expect(bilinearIob(events, T0, 240)).toBeCloseTo(2.6 + 2.475, 10);
    expect(linearIob(events, T0, 240)).toBeCloseTo(2 + 2.25, 10);
  });

  it.each([
    ['bilinear', bilinearIob],
    ['linear', linearIob],
  ])('no events means no IOB (%s)', (_name, model) => {
    expect(model([], T0, DEFAULT_IOB_DURATION_MINUTES)).toBe(0);
  });

  it('the linear model stays available as an alternative', () => {
    const result = calculateDose(
      correctionOnly({ activeInsulinEvents: [{ units: 4, startedAt: T0 - 120 * MIN }] }),
      { iobModel: linearIob },
    );
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    expect(result.breakdown.iobUnits).toBeCloseTo(2, 10);
    // linear leaves more correction standing than the bilinear default (1.5 U) would
    expect(result.doseUnits).toBe(2);
  });

  it('never subtracts below zero, and never touches the food bolus', () => {
    const result = calculateDose(
      correctionOnly({
        carbsGrams: 60,
        icr: 10,
        activeInsulinEvents: [{ units: 20, startedAt: T0 }],
      }),
    );
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    expect(result.breakdown.correctionAfterIobUnits).toBe(0);
    expect(result.breakdown.iobSubtractedUnits).toBe(4);
    expect(result.breakdown.foodBolusUnits).toBe(6);
    expect(result.doseUnits).toBe(6);
  });

  it('honours a configured IOB duration (3 h moves the knee to 90 min)', () => {
    const result = calculateDose(
      correctionOnly({ activeInsulinEvents: [{ units: 4, startedAt: T0 - 90 * MIN }] }),
      { iobDurationMinutes: 180 },
    );
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    expect(result.breakdown.iobUnits).toBeCloseTo(2.6, 10);
    expect(result.breakdown.iobDurationMinutes).toBe(180);
    expect(result.doseUnits).toBe(1.5);
  });

  it.each([
    ['3 h', 180],
    ['5 h', 300],
  ])('the curve still reaches zero at the end of a %s duration', (_name, duration) => {
    expect(bilinearIob([{ units: 4, startedAt: T0 - duration * MIN }], T0, duration)).toBe(0);
  });

  it('honours a swapped-in IOB model', () => {
    const result = calculateDose(correctionOnly(), { iobModel: () => 1.5 });
    expect(dose(result)).toBe(2.5);
  });

  it.each([
    ['a policy that ignores IOB', (): number => 4, 4],
    ['a policy returning a negative, which is clamped to zero', (): number => -5, 0],
  ] as const)('honours %s', (_name, iobSubtractionPolicy, expected) => {
    const result = calculateDose(
      correctionOnly({ activeInsulinEvents: [{ units: 4, startedAt: T0 }] }),
      { iobSubtractionPolicy },
    );
    expect(dose(result)).toBe(expected);
  });
});

// ---------------------------------------------------------------------------
// R7 - activity reduction
// ---------------------------------------------------------------------------
describe('R7 activity reduction', () => {
  it.each([
    ['omitted is treated as 0%', undefined, 6],
    ['0% changes nothing', 0, 6],
    ['25% reduces the total', 25, 4.5],
    ['50% (the maximum) halves the total', 50, 3],
  ])('%s', (_name, activityReductionPercent, expected) => {
    const result = calculateDose(
      input({ carbsGrams: 60, icr: 10, currentGlucose: 110, activityReductionPercent }),
    );
    expect(dose(result)).toBe(expected);
  });

  it('applies to the total, after the correction and IOB', () => {
    const result = calculateDose(
      input({
        carbsGrams: 60,
        icr: 10,
        currentGlucose: 300,
        targetGlucose: 100,
        isf: 50,
        activeInsulinEvents: [{ units: 2, startedAt: T0 }],
        activityReductionPercent: 50,
      }),
    );
    // food 6 + correction (4 - 2 IOB) = 8, less 50% = 4.0
    expect(dose(result)).toBe(4);
  });
});

// ---------------------------------------------------------------------------
// R8 - rounding to the pen increment, exact ties round DOWN
// ---------------------------------------------------------------------------
describe('R8 rounding', () => {
  it.each<[number, PenIncrement, number]>([
    [4.25, 0.5, 4],
    [4.75, 0.5, 4.5],
    [4.2499, 0.5, 4],
    [4.2501, 0.5, 4.5],
    [4.5, 0.5, 4.5],
    [0, 0.5, 0],
    [0.24, 0.5, 0],
    [0.26, 0.5, 0.5],
    [4.5, 1, 4],
    [4.4999, 1, 4],
    [4.5001, 1, 5],
    [7, 1, 7],
  ])('rounds %f at a %f increment to %f', (value, increment, expected) => {
    expect(roundToIncrement(value, increment)).toBe(expected);
  });

  it.each<[string, PenIncrement, number, number]>([
    ['an exact tie rounds down at 0.5 increments', 0.5, 42.5, 4],
    ['an exact tie rounds down at 1.0 increments', 1, 45, 4],
    ['above the tie rounds up at 0.5 increments', 0.5, 42.6, 4.5],
  ])('%s', (_name, penIncrement, carbsGrams, expected) => {
    const result = calculateDose(
      input({ carbsGrams, icr: 10, currentGlucose: 110, penIncrement }),
    );
    expect(dose(result)).toBe(expected);
  });
});

// ---------------------------------------------------------------------------
// R9 - soft cap
// ---------------------------------------------------------------------------
describe('R9 soft cap at 15 units', () => {
  const capInput = (carbsGrams: number) =>
    input({ carbsGrams, icr: 1, currentGlucose: 110, penIncrement: 0.5 });

  // The cap is evaluated against the UNROUNDED dose, so rounding can never duck under it.
  it.each([
    ['exactly 15.0 U unrounded is a plain recommendation', 15, 'RECOMMENDATION', 15],
    ['14.9 U unrounded rounds up to 15.0 and stays a recommendation', 14.9, 'RECOMMENDATION', 15],
    [
      '15.04 U unrounded needs confirmation even though it rounds to 15.0',
      15.04,
      'REQUIRES_HARD_CONFIRMATION',
      15,
    ],
    [
      '15.2 U unrounded needs confirmation even though it rounds to 15.0',
      15.2,
      'REQUIRES_HARD_CONFIRMATION',
      15,
    ],
    ['15.5 U needs hard confirmation', 15.5, 'REQUIRES_HARD_CONFIRMATION', 15.5],
    ['30 U needs hard confirmation', 30, 'REQUIRES_HARD_CONFIRMATION', 30],
  ] as const)('%s', (_name, carbsGrams, kind, expected) => {
    const result = calculateDose(capInput(carbsGrams));
    expect(result.kind).toBe(kind);
    expect(dose(result)).toBe(expected);
  });

  it('reports the unrounded value that tripped the cap', () => {
    const result = calculateDose(capInput(15.04));
    expect(result.kind).toBe('REQUIRES_HARD_CONFIRMATION');
    if (result.kind !== 'REQUIRES_HARD_CONFIRMATION') return;
    expect(result.breakdown.preRoundingTotalUnits).toBeCloseTo(15.04, 10);
    expect(result.doseUnits).toBe(15);
    expect(result.softCapUnits).toBe(15);
  });

  it('hard confirmation carries the reason, the cap and the full breakdown', () => {
    const result = calculateDose(capInput(20));
    expect(result).toMatchObject({
      kind: 'REQUIRES_HARD_CONFIRMATION',
      reason: 'DOSE_EXCEEDS_SOFT_CAP',
      softCapUnits: 15,
      doseUnits: 20,
    });
    expect(result.kind === 'REQUIRES_HARD_CONFIRMATION' && result.breakdown.foodBolusUnits).toBe(
      20,
    );
  });
});

// ---------------------------------------------------------------------------
// R10 - the breakdown shows its work
// ---------------------------------------------------------------------------
describe('R10 breakdown', () => {
  it('reports every intermediate value', () => {
    const result = calculateDose(
      input({
        carbsGrams: 60,
        icr: 10,
        currentGlucose: 300,
        targetGlucose: 100,
        isf: 50,
        glucoseTimestamp: T0 - 5 * MIN,
        activeInsulinEvents: [{ units: 4, startedAt: T0 - 120 * MIN }],
        activityReductionPercent: 10,
        penIncrement: 0.5,
      }),
    );
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    // food 6, correction 4, IOB 2.6 (bilinear, at the knee) -> correction 1.4,
    // subtotal 7.4, -10% = 6.66 -> 6.5
    expect(result.breakdown).toStrictEqual({
      foodBolusUnits: 6,
      correctionBolusUnits: 4,
      glucoseAboveTarget: true,
      iobUnits: expect.closeTo(2.6, 10),
      iobDurationMinutes: 240,
      correctionAfterIobUnits: expect.closeTo(1.4, 10),
      iobSubtractedUnits: expect.closeTo(2.6, 10),
      subtotalUnits: expect.closeTo(7.4, 10),
      activityReductionPercent: 10,
      activityReductionUnits: expect.closeTo(0.74, 10),
      preRoundingTotalUnits: expect.closeTo(6.66, 10),
      penIncrementUnits: 0.5,
      roundingAdjustmentUnits: expect.closeTo(-0.16, 10),
      totalUnits: 6.5,
      glucoseAgeMinutes: 5,
      warnings: [],
    });
    expect(result.doseUnits).toBe(result.breakdown.totalUnits);
  });
});

// ---------------------------------------------------------------------------
// R11 - determinism
// ---------------------------------------------------------------------------
describe('R11 determinism', () => {
  it('same input, same output, every time', () => {
    const args = input({ activeInsulinEvents: [{ units: 3, startedAt: T0 - 77 * MIN }] });
    const first = calculateDose(args);
    for (let i = 0; i < 5; i += 1) {
      expect(calculateDose(args)).toStrictEqual(first);
    }
  });
});

// ---------------------------------------------------------------------------
// R12 - BELOW_TARGET_WITH_IOB warning
// ---------------------------------------------------------------------------
describe('R12 below-target-with-IOB warning', () => {
  const warningsOf = (result: DoseResult) =>
    result.kind === 'RECOMMENDATION' ? result.breakdown.warnings : undefined;

  it('warns on the 75 / 110 / 4 U / 60 g case without changing the dose', () => {
    const below = input({
      carbsGrams: 60,
      icr: 15,
      currentGlucose: 75,
      targetGlucose: 110,
      activeInsulinEvents: [{ units: 4, startedAt: T0 }],
    });
    const result = calculateDose(below);
    expect(warningsOf(result)).toStrictEqual(['BELOW_TARGET_WITH_IOB']);
    // the dose is identical to the same case with no insulin on board: 60/15 = 4.0 U
    expect(dose(result)).toBe(4);
    expect(dose(calculateDose({ ...below, activeInsulinEvents: [] }))).toBe(4);
  });

  it.each<[string, number, InsulinEvent[], WarningCode[]]>([
    ['below target with no IOB', 75, [], []],
    ['at target with IOB', 110, [{ units: 4, startedAt: T0 }], []],
    ['above target with IOB', 200, [{ units: 4, startedAt: T0 }], []],
    [
      'below target with fully decayed IOB',
      75,
      [{ units: 4, startedAt: T0 - 240 * MIN }],
      [],
    ],
    [
      'below target with partially decayed IOB',
      75,
      [{ units: 4, startedAt: T0 - 120 * MIN }],
      ['BELOW_TARGET_WITH_IOB'],
    ],
  ])('warning state for %s', (_name, currentGlucose, activeInsulinEvents, expected) => {
    const result = calculateDose(
      input({ carbsGrams: 30, icr: 10, currentGlucose, targetGlucose: 110, activeInsulinEvents }),
    );
    expect(warningsOf(result)).toStrictEqual(expected);
  });
});

// ---------------------------------------------------------------------------
// R13 - device clock (see "Device clock" in README.md)
// ---------------------------------------------------------------------------
describe('R13 device clock', () => {
  it('reading age depends only on the supplied now, never on a real clock', () => {
    const shiftMs = 365 * 24 * 60 * MIN;
    const base = calculateDose(input({ now: T0, glucoseTimestamp: T0 - 5 * MIN }));
    const shifted = calculateDose(
      input({ now: T0 + shiftMs, glucoseTimestamp: T0 + shiftMs - 5 * MIN }),
    );
    expect(shifted).toStrictEqual(base);
  });

  it('a device clock running 20 min fast refuses a reading that is actually fresh', () => {
    const takenAt = T0;
    expect(calculateDose(input({ now: takenAt, glucoseTimestamp: takenAt })).kind).toBe(
      'RECOMMENDATION',
    );
    expect(calculateDose(input({ now: T0 + 20 * MIN, glucoseTimestamp: takenAt }))).toMatchObject({
      kind: 'REFUSED',
      reason: 'GLUCOSE_READING_STALE',
    });
  });

  it('a device clock running 20 min slow makes a 20-min-old reading look fresh', () => {
    // The hazard the mobile layer must prevent: the engine cannot detect this, because a
    // skewed `now` and a correctly-stamped reading are indistinguishable from a fresh pair.
    const takenAt = T0 - 20 * MIN;
    const result = calculateDose(input({ now: takenAt, glucoseTimestamp: takenAt }));
    expect(result.kind).toBe('RECOMMENDATION');
    expect(result.kind === 'RECOMMENDATION' && result.breakdown.glucoseAgeMinutes).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// R14 the alternative IOB policy. NOT the default - see README "IOB policy".
// ---------------------------------------------------------------------------

describe('R14 iobPolicy reduce-total', () => {
  /** The worked example from README and from R12, asserted under BOTH policies at once. */
  const workedExample = input({
    carbsGrams: 60,
    icr: 15,
    isf: 50,
    currentGlucose: 75,
    targetGlucose: 110,
    activeInsulinEvents: [{ units: 4, startedAt: T0 }],
    penIncrement: 0.5,
  });

  it('the 75 / 110 / 4 U / 60 g case: 4.0 U by default, 0 U under reduce-total', () => {
    // The contrast IS the assertion. A clinician choosing between these policies is choosing
    // between giving a full meal dose at 75 mg/dL with 4 U active, and giving nothing at all
    // for a 60 g meal. Both are defensible and both can harm; see README assumption 16.
    expect(dose(calculateDose(workedExample))).toBe(4);
    expect(dose(calculateDose(workedExample, { iobPolicy: 'correction-only' }))).toBe(4);
    expect(dose(calculateDose(workedExample, { iobPolicy: 'reduce-total' }))).toBe(0);
  });

  it('reports the signed correction and the floor it applied', () => {
    const result = calculateDose(workedExample, { iobPolicy: 'reduce-total' });
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    const b = result.breakdown;
    expect(b.foodBolusUnits).toBeCloseTo(4, 10);
    // (75 - 110) / 50 = -0.7, where the default policy would report 0.
    expect(b.correctionBolusUnits).toBeCloseTo(-0.7, 10);
    expect(b.glucoseAboveTarget).toBe(false);
    expect(b.correctionAfterIobUnits).toBeCloseTo(-4.7, 10);
    expect(b.iobSubtractedUnits).toBeCloseTo(4, 10);
    expect(b.subtotalUnits).toBe(0);
    // 4.0 - 4.7 = -0.7, so the floor removed 0.7 U. Without this field the breakdown would not
    // add up and the UI could not show its work.
    expect(b.belowZeroFloorUnits).toBeCloseTo(0.7, 10);
    expect(b.foodBolusUnits + b.correctionAfterIobUnits + (b.belowZeroFloorUnits ?? 0)).toBeCloseTo(
      b.subtotalUnits,
      10,
    );
  });

  it('the default policy emits no floor field at all, so its breakdown shape is unchanged', () => {
    const result = calculateDose(workedExample);
    expect(result.kind).toBe('RECOMMENDATION');
    if (result.kind !== 'RECOMMENDATION') return;
    expect(result.breakdown).not.toHaveProperty('belowZeroFloorUnits');
    expect(result.breakdown.correctionBolusUnits).toBe(0);
  });

  it('still warns below target, now alongside a changed number', () => {
    const result = calculateDose(workedExample, { iobPolicy: 'reduce-total' });
    expect(result.kind === 'RECOMMENDATION' && result.breakdown.warnings).toStrictEqual([
      'BELOW_TARGET_WITH_IOB',
    ]);
  });

  it.each<[string, Partial<DoseInput>, number, number]>([
    // name, overrides, default dose, reduce-total dose
    ['below target with no IOB at all', { activeInsulinEvents: [] }, 4, 3.5],
    ['at target with IOB', { currentGlucose: 110 }, 4, 0],
    [
      'above target where IOB exceeds the correction, eating into the food bolus',
      { currentGlucose: 120 },
      4,
      0,
    ],
    [
      'above target where the correction exceeds IOB - both policies agree',
      { currentGlucose: 300, activeInsulinEvents: [{ units: 1, startedAt: T0 }] },
      7,
      7,
    ],
    ['no IOB and above target - both policies agree', { currentGlucose: 300, activeInsulinEvents: [] }, 8, 8],
  ])('%s', (_name, over, defaultDose, reduceTotalDose) => {
    const i = { ...workedExample, ...over };
    expect(dose(calculateDose(i))).toBe(defaultDose);
    expect(dose(calculateDose(i, { iobPolicy: 'reduce-total' }))).toBe(reduceTotalDose);
  });

  it('a huge IOB floors the dose at zero rather than going negative', () => {
    const result = calculateDose(
      { ...workedExample, activeInsulinEvents: [{ units: 30, startedAt: T0 }] },
      { iobPolicy: 'reduce-total' },
    );
    expect(dose(result)).toBe(0);
    expect(result.kind === 'RECOMMENDATION' && result.breakdown.subtotalUnits).toBe(0);
  });

  it('ignores iobSubtractionPolicy, because the default one would clamp this policy away', () => {
    // Specified rather than accidental: the default subtraction function clamps at zero
    // internally, so honouring it here would silently disable reduce-total.
    const ignored = calculateDose(workedExample, {
      iobPolicy: 'reduce-total',
      iobSubtractionPolicy: () => 99,
    });
    expect(dose(ignored)).toBe(0);
    // ...while under the default policy that same function is honoured. Note the soft cap
    // changes the result KIND rather than clamping the number: 4.0 + 99 = 103 U.
    const honoured = calculateDose(workedExample, { iobSubtractionPolicy: () => 99 });
    expect(honoured.kind).toBe('REQUIRES_HARD_CONFIRMATION');
    expect(dose(honoured)).toBe(103);
  });

  it('is still deterministic and still refuses bad input', () => {
    const i = { ...workedExample, isf: 0 };
    expect(calculateDose(i, { iobPolicy: 'reduce-total' }).kind).toBe('REFUSED');
    const a = calculateDose(workedExample, { iobPolicy: 'reduce-total' });
    const b = calculateDose(workedExample, { iobPolicy: 'reduce-total' });
    expect(a).toStrictEqual(b);
  });

  it('a hypo still locks out under reduce-total - the gate order is unchanged', () => {
    const result = calculateDose(
      { ...workedExample, currentGlucose: 65 },
      { iobPolicy: 'reduce-total' },
    );
    expect(result.kind).toBe('LOCKOUT');
    expect(result).not.toHaveProperty('doseUnits');
  });
});
