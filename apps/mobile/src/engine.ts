/**
 * The app's ONLY contact with dose arithmetic.
 *
 * This module maps stored rows into a `DoseInput` and hands the engine's result straight back.
 * It contains no formula, no rounding, no threshold and no clamp - every one of those lives in
 * `@insuliscan/dosing-engine`, is covered to 100% branches there, and is traced to a test in
 * docs/traceability.md. If a dose number ever looks wrong, there is exactly one place to look.
 */
import { calculateDose } from '@insuliscan/dosing-engine';
import type { DoseInput, DoseResult } from '@insuliscan/dosing-engine';

import { elapsedMsSince } from './clock';
import type { Stamp, StoredStamp } from './clock';
import { activeInsulinEvents } from './db/repo';
import type { ParameterSet } from './db/repo';
import type { SqlDriver } from './db/driver';

/**
 * Recorded with every calculation so a stored dose can be re-run years later. Bumped by hand
 * when the engine changes in a way that could change a number.
 */
export const ENGINE_VERSION = '0.4.0';

export interface DoseRequest {
  parameterSet: ParameterSet;
  glucoseMgdl: number;
  /** The reading instant on both clocks; its age is taken from whichever reports more. */
  glucoseMeasured: StoredStamp;
  carbsGrams: number;
  carbsUserConfirmed: boolean;
  now: Stamp;
}

export interface DoseOutcome {
  input: DoseInput;
  result: DoseResult;
}

/**
 * The engine computes the reading's age as `now - glucoseTimestamp`, so the app hands it a
 * timestamp rebased onto the CONSERVATIVE elapsed time: `now - max(wall, monotonic)`. Whichever
 * clock reports more time passed is the one the engine effectively sees.
 *
 * Not clamped at zero, unlike the IOB events: a reading stamped in the future should be refused
 * (GLUCOSE_TIMESTAMP_IN_FUTURE), not silently treated as fresh.
 */
export const conservativeGlucoseTimestamp = (request: DoseRequest): number =>
  request.now.wallMs - elapsedMsSince(request.glucoseMeasured, request.now);

export const buildDoseInput = (
  request: DoseRequest,
  insulinEvents: readonly { units: number; startedAt: number }[],
): DoseInput => ({
  carbsGrams: request.carbsGrams,
  carbsUserConfirmed: request.carbsUserConfirmed,
  currentGlucose: request.glucoseMgdl,
  glucoseTimestamp: conservativeGlucoseTimestamp(request),
  now: request.now.wallMs,
  icr: request.parameterSet.icr,
  isf: request.parameterSet.isf,
  targetGlucose: request.parameterSet.targetGlucoseMgdl,
  activeInsulinEvents: insulinEvents,
  penIncrement: request.parameterSet.penIncrement,
});

/** Reads IOB from storage, calls the engine, returns both the input and the verdict. */
export const requestDose = async (db: SqlDriver, request: DoseRequest): Promise<DoseOutcome> => {
  const events = await activeInsulinEvents(
    db,
    request.now,
    request.parameterSet.iobDurationMinutes,
  );
  const input = buildDoseInput(request, events);
  const result = calculateDose(input, {
    iobDurationMinutes: request.parameterSet.iobDurationMinutes,
  });
  return { input, result };
};
