/**
 * Differential test: the TypeScript engine against the Python reference in reference.py.
 *
 * The reference was transcribed from README.md rather than from src/*.ts, so agreement is
 * evidence that the implementation matches the written specification. Disagreement is a finding
 * about one side or the other and must be argued, not patched away.
 *
 * LIMITATION, stated rather than buried: the same author wrote the README and the TypeScript, so
 * this cannot catch a misreading of clinical intent made consistently in both. It catches
 * transcription slips, operation-order differences, float handling and gate-order mistakes.
 *
 * Run `npm run differential`, which regenerates cases.json first. This test FAILS if the file is
 * missing - a safety check that silently skips is worse than no check at all.
 */
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { calculateDose } from '../src/index';
import type { DoseConfig, DoseInput } from '../src/types';

const CASES_PATH = join(dirname(fileURLToPath(import.meta.url)), 'cases.json');

/** Undo the sentinels reference.py uses for values JSON cannot represent. */
const revive = (value: unknown): unknown => {
  if (value === '__NaN__') return Number.NaN;
  if (value === '__Infinity__') return Number.POSITIVE_INFINITY;
  if (value === '__-Infinity__') return Number.NEGATIVE_INFINITY;
  if (Array.isArray(value)) return value.map(revive);
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, item]) => [key, revive(item)]),
    );
  }
  return value;
};

interface Case {
  input: DoseInput;
  config?: DoseConfig;
  expected: Record<string, unknown>;
}

interface Payload {
  seed: number;
  boundaryCount: number;
  randomCount: number;
  cases: Case[];
}

const load = (): Payload => {
  if (!existsSync(CASES_PATH)) {
    throw new Error(
      `${CASES_PATH} is missing. Run \`npm run differential\`, which generates it with ` +
        'differential/reference.py (Python 3, standard library only).',
    );
  }
  return revive(JSON.parse(readFileSync(CASES_PATH, 'utf8'))) as Payload;
};

/** Both sides are IEEE-754 doing the same operations, so agreement should be near-exact. */
const TOLERANCE = 1e-12;

const BREAKDOWN_NUMBERS = [
  'foodBolusUnits',
  'correctionBolusUnits',
  'iobUnits',
  'iobDurationMinutes',
  'correctionAfterIobUnits',
  'iobSubtractedUnits',
  'subtotalUnits',
  'activityReductionPercent',
  'activityReductionUnits',
  'preRoundingTotalUnits',
  'penIncrementUnits',
  'roundingAdjustmentUnits',
  'totalUnits',
  'glucoseAgeMinutes',
] as const;

interface Disagreement {
  index: number;
  field: string;
  reference: unknown;
  engine: unknown;
  input: DoseInput;
  config?: DoseConfig | undefined;
}

const compare = (index: number, testCase: Case): Disagreement[] => {
  const actual = calculateDose(testCase.input, testCase.config ?? {});
  const expected = testCase.expected;
  const found: Disagreement[] = [];
  const note = (field: string, reference: unknown, engine: unknown) =>
    found.push({
      index,
      field,
      reference,
      engine,
      input: testCase.input,
      config: testCase.config,
    });

  if (actual.kind !== expected.kind) {
    note('kind', expected.kind, actual.kind);
    return found; // the shapes differ, so field-by-field comparison would be noise
  }

  if (actual.kind === 'REFUSED' || actual.kind === 'LOCKOUT') {
    if (actual.reason !== expected.reason) note('reason', expected.reason, actual.reason);
    return found;
  }

  if (Math.abs(actual.doseUnits - (expected.doseUnits as number)) > TOLERANCE) {
    note('doseUnits', expected.doseUnits, actual.doseUnits);
  }
  if (actual.kind === 'REQUIRES_HARD_CONFIRMATION' && actual.reason !== expected.reason) {
    note('reason', expected.reason, actual.reason);
  }

  const expectedBreakdown = expected.breakdown as Record<string, unknown>;
  for (const field of BREAKDOWN_NUMBERS) {
    const mine = actual.breakdown[field];
    const theirs = expectedBreakdown[field] as number;
    if (Math.abs(mine - theirs) > TOLERANCE) note(`breakdown.${field}`, theirs, mine);
  }
  // Optional field, present only under iobPolicy 'reduce-total'. Checked for PRESENCE as well as
  // value, so the engine emitting it under the default policy - or dropping it under the
  // alternative - is a disagreement rather than something nobody notices.
  const myFloor = actual.breakdown.belowZeroFloorUnits;
  const theirFloor = expectedBreakdown['belowZeroFloorUnits'] as number | undefined;
  if ((myFloor === undefined) !== (theirFloor === undefined)) {
    note('breakdown.belowZeroFloorUnits (presence)', theirFloor, myFloor);
  } else if (
    myFloor !== undefined &&
    theirFloor !== undefined &&
    Math.abs(myFloor - theirFloor) > TOLERANCE
  ) {
    note('breakdown.belowZeroFloorUnits', theirFloor, myFloor);
  }

  if (actual.breakdown.glucoseAboveTarget !== expectedBreakdown.glucoseAboveTarget) {
    note(
      'breakdown.glucoseAboveTarget',
      expectedBreakdown.glucoseAboveTarget,
      actual.breakdown.glucoseAboveTarget,
    );
  }
  const theirWarnings = (expectedBreakdown.warnings as string[]).join(',');
  const myWarnings = [...actual.breakdown.warnings].join(',');
  if (theirWarnings !== myWarnings) note('breakdown.warnings', theirWarnings, myWarnings);

  return found;
};

describe('the TypeScript engine agrees with the Python reference', () => {
  const payload = load();

  it('loaded a meaningful corpus', () => {
    expect(payload.cases.length).toBeGreaterThanOrEqual(5000);
    expect(payload.boundaryCount).toBeGreaterThan(80);
  });

  it('agrees on every case', () => {
    const disagreements = payload.cases.flatMap((testCase, index) => compare(index, testCase));

    if (disagreements.length > 0) {
      const sample = disagreements.slice(0, 20).map((d) => ({
        case: d.index,
        field: d.field,
        reference: d.reference,
        engine: d.engine,
        input: d.input,
        config: d.config,
      }));
      throw new Error(
        `${disagreements.length} of ${payload.cases.length} cases disagree. ` +
          `First ${sample.length}:\n${JSON.stringify(sample, null, 2)}`,
      );
    }
    expect(disagreements).toEqual([]);
  });

  it('exercises every outcome kind, so agreement is not vacuous', () => {
    const kinds = new Set(payload.cases.map((c) => c.expected.kind));
    expect([...kinds].sort()).toEqual([
      'LOCKOUT',
      'RECOMMENDATION',
      'REFUSED',
      'REQUIRES_HARD_CONFIRMATION',
    ]);
  });

  it('exercises every reason code the engine can emit', () => {
    const reasons = new Set(
      payload.cases
        .map((c) => c.expected.reason)
        .filter((reason): reason is string => typeof reason === 'string'),
    );
    for (const reason of [
      'NON_FINITE_INPUT',
      'CARBS_NEGATIVE',
      'CARBS_IMPLAUSIBLY_LARGE',
      'GLUCOSE_OUT_OF_RANGE',
      'ICR_OUT_OF_RANGE',
      'ISF_OUT_OF_RANGE',
      'TARGET_OUT_OF_RANGE',
      'ACTIVITY_REDUCTION_OUT_OF_RANGE',
      'PEN_INCREMENT_UNSUPPORTED',
      'IOB_DURATION_OUT_OF_RANGE',
      'INSULIN_EVENT_INVALID',
      'GLUCOSE_TIMESTAMP_IN_FUTURE',
      'GLUCOSE_READING_STALE',
      'CARBS_NOT_USER_CONFIRMED',
      'GLUCOSE_BELOW_HYPO_THRESHOLD',
      'DOSE_EXCEEDS_SOFT_CAP',
    ]) {
      expect(reasons, `no case produced ${reason}`).toContain(reason);
    }
  });
});
