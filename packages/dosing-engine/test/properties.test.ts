import fc from 'fast-check';
import { describe, expect, it } from 'vitest';
import { SOFT_CAP_UNITS, bilinearIob, calculateDose, linearIob } from '../src/index';
import type { DoseInput, DoseResult, PenIncrement } from '../src/types';

const MIN = 60_000;
const T0 = Date.UTC(2026, 0, 1, 12, 0, 0);

const finite = (min: number, max: number) =>
  fc.double({ min, max, noNaN: true, noDefaultInfinity: true });

/**
 * Arbitrary TYPE-CORRECT input, with values ranging well outside the plausible bounds so
 * the refusal paths are exercised too. Type violations (null, wrong shapes) are out of
 * scope: TypeScript is the guard there, not a runtime check.
 */
const anyInput: fc.Arbitrary<DoseInput> = fc.record({
  carbsGrams: finite(-50, 500),
  carbsUserConfirmed: fc.boolean(),
  currentGlucose: finite(0, 800),
  glucoseTimestamp: fc.integer({ min: T0 - 120 * MIN, max: T0 + 120 * MIN }),
  now: fc.constant(T0),
  icr: finite(-5, 200),
  isf: finite(-5, 400),
  targetGlucose: finite(40, 250),
  activeInsulinEvents: fc.array(
    fc.record({
      units: finite(0, 30),
      startedAt: fc.integer({ min: T0 - 600 * MIN, max: T0 + MIN }),
    }),
    { maxLength: 6 },
  ),
  penIncrement: fc.constantFrom<PenIncrement>(0.5, 1),
  activityReductionPercent: fc.option(finite(-10, 60), { nil: undefined }),
});

const doseOf = (result: DoseResult): number | undefined =>
  result.kind === 'RECOMMENDATION' || result.kind === 'REQUIRES_HARD_CONFIRMATION'
    ? result.doseUnits
    : undefined;

describe('properties', () => {
  it('P1 never throws, and always returns a known kind', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const kind = calculateDose(i).kind;
        expect(['RECOMMENDATION', 'REQUIRES_HARD_CONFIRMATION', 'LOCKOUT', 'REFUSED']).toContain(
          kind,
        );
      }),
    );
  });

  it('P2 a dose is never negative', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const units = doseOf(calculateDose(i));
        expect(units === undefined || units >= 0).toBe(true);
      }),
    );
  });

  it('P3 a plain RECOMMENDATION never exceeds the soft cap, rounded or unrounded', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const result = calculateDose(i);
        if (result.kind === 'RECOMMENDATION') {
          expect(result.breakdown.preRoundingTotalUnits).toBeLessThanOrEqual(SOFT_CAP_UNITS);
          expect(result.doseUnits).toBeLessThanOrEqual(SOFT_CAP_UNITS);
        }
      }),
    );
  });

  it('P4 a dose is always an exact multiple of the pen increment', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const units = doseOf(calculateDose(i));
        if (units !== undefined) {
          expect(Number.isInteger(units / i.penIncrement)).toBe(true);
        }
      }),
    );
  });

  it('P5 LOCKOUT and REFUSED never carry a dose', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const result = calculateDose(i);
        if (result.kind === 'LOCKOUT' || result.kind === 'REFUSED') {
          expect(result).not.toHaveProperty('doseUnits');
        }
      }),
    );
  });

  it('P6 more carbs never lowers the dose', () => {
    fc.assert(
      fc.property(anyInput, finite(0, 200), (i, extraCarbs) => {
        const low = doseOf(calculateDose(i));
        const high = doseOf(calculateDose({ ...i, carbsGrams: i.carbsGrams + extraCarbs }));
        if (low !== undefined && high !== undefined) {
          expect(high).toBeGreaterThanOrEqual(low);
        }
      }),
    );
  });

  it('P7 the breakdown total always equals the reported dose', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const result = calculateDose(i);
        if (result.kind === 'RECOMMENDATION' || result.kind === 'REQUIRES_HARD_CONFIRMATION') {
          expect(result.breakdown.totalUnits).toBe(result.doseUnits);
        }
      }),
    );
  });

  it('P8 bilinear IOB decays monotonically, stays in [0, units], and never dips below linear', () => {
    fc.assert(
      fc.property(
        finite(0.5, 20),
        fc.integer({ min: 0, max: 600 }),
        fc.integer({ min: 0, max: 600 }),
        fc.integer({ min: 180, max: 300 }),
        (units, elapsedMinutes, laterByMinutes, durationMinutes) => {
          const at = (elapsed: number, model: typeof bilinearIob) =>
            model([{ units, startedAt: T0 - elapsed * MIN }], T0, durationMinutes);
          const nowUnits = at(elapsedMinutes, bilinearIob);
          const laterUnits = at(elapsedMinutes + laterByMinutes, bilinearIob);
          expect(nowUnits).toBeGreaterThanOrEqual(0);
          expect(nowUnits).toBeLessThanOrEqual(units);
          expect(nowUnits).toBeGreaterThanOrEqual(laterUnits - 1e-9);
          expect(nowUnits).toBeGreaterThanOrEqual(at(elapsedMinutes, linearIob) - 1e-9);
        },
      ),
    );
  });

  it('P9 a warning never changes the dose number', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const result = calculateDose(i);
        if (result.kind !== 'RECOMMENDATION' && result.kind !== 'REQUIRES_HARD_CONFIRMATION') {
          return;
        }
        // The same case with no insulin on board carries no warning, and the dose only
        // differs by the IOB subtraction - never by the warning itself.
        if (result.breakdown.warnings.includes('BELOW_TARGET_WITH_IOB')) {
          const withoutIob = calculateDose({ ...i, activeInsulinEvents: [] });
          expect(doseOf(withoutIob)).toBe(result.doseUnits);
        }
      }),
    );
  });

  it('P10 reduce-total never recommends more than the default policy', () => {
    // Provable rather than hopeful: afterIob_reduceTotal <= afterIob_default pointwise, because
    // signedCorrection <= max(0, signedCorrection) and the default additionally clamps at zero.
    // Everything downstream - the zero floor, the activity scaling, the rounding - is monotone.
    fc.assert(
      fc.property(anyInput, (i) => {
        const base = calculateDose(i);
        const reduced = calculateDose(i, { iobPolicy: 'reduce-total' });
        // The policy must not change which gate fires: refusals and lockouts are upstream of it.
        expect(reduced.kind).toBe(base.kind);
        const a = doseOf(base);
        const b = doseOf(reduced);
        if (a === undefined || b === undefined) {
          return;
        }
        expect(b).toBeLessThanOrEqual(a);
      }),
    );
  });

  it('P11 reduce-total never returns a negative dose either', () => {
    fc.assert(
      fc.property(anyInput, (i) => {
        const result = calculateDose(i, { iobPolicy: 'reduce-total' });
        const d = doseOf(result);
        if (d !== undefined) {
          expect(d).toBeGreaterThanOrEqual(0);
        }
      }),
    );
  });
});
