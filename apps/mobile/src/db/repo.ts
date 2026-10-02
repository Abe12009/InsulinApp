/**
 * Typed storage operations. Every write is an INSERT - the append-only triggers in schema.ts
 * reject anything else, so "edit" always means "insert a new row".
 */
import type { Breakdown, DoseResult, InsulinEvent, PenIncrement } from '@insuliscan/dosing-engine';

import { newId } from '../ids';
import type { SqlDriver } from './driver';
import { APPEND_ONLY_TRIGGERS_SQL, SCHEMA_SQL } from './schema';

export interface ParameterSet {
  id: string;
  version: number;
  effectiveFrom: number;
  insulinType: string;
  penIncrement: PenIncrement;
  iobDurationMinutes: number;
  icr: number;
  isf: number;
  targetGlucoseMgdl: number;
}

export interface GlucoseEntry {
  id: string;
  valueMgdl: number;
  measuredAt: number;
}

export const migrate = async (db: SqlDriver): Promise<void> => {
  await db.exec(SCHEMA_SQL);
  await db.exec(APPEND_ONLY_TRIGGERS_SQL);
};

// --------------------------------------------------------------------------------------
// Parameter sets - versioned, never edited in place
// --------------------------------------------------------------------------------------

/**
 * Saves therapy parameters as a NEW version. There is deliberately no update function: an
 * UPDATE would be refused by the trigger anyway, and a past dose must stay traceable to the
 * exact settings that produced it (docs/adr/0004).
 */
export const saveParameterSet = async (
  db: SqlDriver,
  values: Omit<ParameterSet, 'id' | 'version' | 'effectiveFrom'>,
  now: number,
): Promise<ParameterSet> => {
  const previous = await getCurrentParameterSet(db);
  const id = newId();
  const version = (previous?.version ?? 0) + 1;
  await db.run(
    `INSERT INTO parameter_sets
       (id, version, effective_from, insulin_type, pen_increment, iob_duration_minutes,
        supersedes_id, recorded_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
    [
      id,
      version,
      now,
      values.insulinType,
      values.penIncrement,
      values.iobDurationMinutes,
      previous?.id ?? null,
      now,
    ],
  );
  // One all-day segment. The server models a full 24 h schedule; the UI edits only this one.
  await db.run(
    `INSERT INTO parameter_segments
       (id, parameter_set_id, start_minute, end_minute, icr, isf, target_glucose_mgdl)
     VALUES (?, ?, 0, 1440, ?, ?, ?)`,
    [newId(), id, values.icr, values.isf, values.targetGlucoseMgdl],
  );
  return { id, version, effectiveFrom: now, ...values };
};

interface ParameterRow {
  id: string;
  version: number;
  effective_from: number;
  insulin_type: string;
  pen_increment: number;
  iob_duration_minutes: number;
  icr: number;
  isf: number;
  target_glucose_mgdl: number;
}

export const getCurrentParameterSet = async (db: SqlDriver): Promise<ParameterSet | null> => {
  const rows = await db.all<ParameterRow>(
    `SELECT p.id, p.version, p.effective_from, p.insulin_type, p.pen_increment,
            p.iob_duration_minutes, s.icr, s.isf, s.target_glucose_mgdl
       FROM parameter_sets p
       JOIN parameter_segments s ON s.parameter_set_id = p.id
      ORDER BY p.version DESC
      LIMIT 1`,
  );
  const row = rows[0];
  if (!row) return null;
  return {
    id: row.id,
    version: row.version,
    effectiveFrom: row.effective_from,
    insulinType: row.insulin_type,
    penIncrement: row.pen_increment === 1 ? 1 : 0.5,
    iobDurationMinutes: row.iob_duration_minutes,
    icr: row.icr,
    isf: row.isf,
    targetGlucoseMgdl: row.target_glucose_mgdl,
  };
};

// --------------------------------------------------------------------------------------
// Clinical events
// --------------------------------------------------------------------------------------

export const saveGlucoseEntry = async (
  db: SqlDriver,
  valueMgdl: number,
  measuredAt: number,
  now: number,
): Promise<GlucoseEntry> => {
  const id = newId();
  await db.run(
    `INSERT INTO glucose_entries
       (id, value_mgdl, entered_value, entered_unit, measured_at, recorded_at)
     VALUES (?, ?, ?, 'mg_dl', ?, ?)`,
    [id, valueMgdl, valueMgdl, measuredAt, now],
  );
  return { id, valueMgdl, measuredAt };
};

export const saveMeal = async (
  db: SqlDriver,
  confirmedCarbsG: number,
  entryMethod: 'keypad' | 'slider',
  now: number,
): Promise<string> => {
  const id = newId();
  await db.run(
    `INSERT INTO meals
       (id, confirmed_carbs_g, confirmed_at, eaten_at, entry_method, recorded_at)
     VALUES (?, ?, ?, ?, ?, ?)`,
    [id, confirmedCarbsG, now, now, entryMethod, now],
  );
  return id;
};

/**
 * Stored when a result is SHOWN, whatever the outcome - a refusal and a lockout are part of the
 * record of what the app told the user. Mirrors the server's reproducibility contract: the
 * exact inputs, the engine version, the outcome variant and its payload.
 */
export const saveDoseCalculation = async (
  db: SqlDriver,
  args: {
    id: string;
    parameterSetId: string;
    glucoseEntryId: string | null;
    mealId: string | null;
    engineVersion: string;
    engineInputs: unknown;
    result: DoseResult;
    calculatedAt: number;
  },
  now: number,
): Promise<void> => {
  // Bound to a const so TypeScript narrows the union; `args.result` is a property access and
  // would not narrow through the `hasDose` alias.
  const result = args.result;
  const hasDose =
    result.kind === 'RECOMMENDATION' || result.kind === 'REQUIRES_HARD_CONFIRMATION';
  const breakdown: Breakdown | null = hasDose ? result.breakdown : null;
  // RECOMMENDATION is the only variant without a reason; the other three all carry one.
  const reasonCode = result.kind === 'RECOMMENDATION' ? null : result.reason;

  await db.run(
    `INSERT INTO dose_calculations
       (id, parameter_set_id, glucose_entry_id, meal_id, engine_version, engine_inputs,
        outcome, reason_code, dose_units, breakdown, warnings, calculated_at, recorded_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    [
      args.id,
      args.parameterSetId,
      args.glucoseEntryId,
      args.mealId,
      args.engineVersion,
      JSON.stringify(args.engineInputs),
      result.kind,
      reasonCode,
      hasDose ? result.doseUnits : null,
      breakdown ? JSON.stringify(breakdown) : null,
      JSON.stringify(breakdown?.warnings ?? []),
      args.calculatedAt,
      now,
    ],
  );
};

/**
 * Written ONLY from the explicit "I injected" tap, with the dose the user actually dialled -
 * which may differ from the suggestion. Nothing else in the app writes here, so an injection
 * is never inferred from a calculation.
 */
export const saveInjection = async (
  db: SqlDriver,
  args: { doseCalculationId: string | null; units: number; insulinType: string; injectedAt: number },
  now: number,
): Promise<string> => {
  const id = newId();
  await db.run(
    `INSERT INTO injections
       (id, dose_calculation_id, units, insulin_type, injected_at, recorded_at)
     VALUES (?, ?, ?, ?, ?, ?)`,
    [id, args.doseCalculationId, args.units, args.insulinType, args.injectedAt, now],
  );
  return id;
};

/**
 * Injections still inside the insulin-action window, as the engine's `activeInsulinEvents`.
 * Corrected rows are excluded, matching the server's `current_injections` view.
 */
export const activeInsulinEvents = async (
  db: SqlDriver,
  now: number,
  iobDurationMinutes: number,
): Promise<InsulinEvent[]> => {
  const since = now - iobDurationMinutes * 60_000;
  const rows = await db.all<{ units: number; injected_at: number }>(
    `SELECT units, injected_at FROM injections i
      WHERE injected_at > ? AND injected_at <= ?
        AND NOT EXISTS (SELECT 1 FROM injections c WHERE c.correction_of_id = i.id)
      ORDER BY injected_at DESC`,
    [since, now],
  );
  return rows.map((row) => ({ units: row.units, startedAt: row.injected_at }));
};

export interface LoggedInjection {
  id: string;
  units: number;
  insulinType: string;
  injectedAt: number;
  doseCalculationId: string | null;
}

/**
 * The most recent injection that nothing corrects - what the user should see as "last injection",
 * and the row a correction would attach to. Same not-superseded rule as `activeInsulinEvents` and
 * as the server's `current_injections` view.
 */
export const latestInjection = async (db: SqlDriver): Promise<LoggedInjection | null> => {
  const rows = await db.all<{
    id: string;
    units: number;
    insulin_type: string;
    injected_at: number;
    dose_calculation_id: string | null;
  }>(
    `SELECT id, units, insulin_type, injected_at, dose_calculation_id FROM injections i
      WHERE NOT EXISTS (SELECT 1 FROM injections c WHERE c.correction_of_id = i.id)
      ORDER BY injected_at DESC, recorded_at DESC
      LIMIT 1`,
  );
  const row = rows[0];
  if (!row) return null;
  return {
    id: row.id,
    units: row.units,
    insulinType: row.insulin_type,
    injectedAt: row.injected_at,
    doseCalculationId: row.dose_calculation_id,
  };
};

/**
 * Corrects a logged injection by INSERTING a row that points at the original. The original stays
 * exactly as recorded - it is what the user believed at the time, and the local append-only
 * trigger would refuse an UPDATE anyway (ADR 0004).
 *
 * The correcting row inherits the original's insulin type and its link to the calculation, so the
 * chain from suggestion to what was actually taken survives the correction.
 */
export const correctInjection = async (
  db: SqlDriver,
  original: LoggedInjection,
  corrected: { units: number; injectedAt: number },
  now: number,
): Promise<string> => {
  const id = newId();
  await db.run(
    `INSERT INTO injections
       (id, dose_calculation_id, units, insulin_type, injected_at, recorded_at, correction_of_id)
     VALUES (?, ?, ?, ?, ?, ?, ?)`,
    [
      id,
      original.doseCalculationId,
      corrected.units,
      original.insulinType,
      corrected.injectedAt,
      now,
      original.id,
    ],
  );
  return id;
};

export const countRows = async (db: SqlDriver, table: string): Promise<number> => {
  const rows = await db.all<{ n: number }>(`SELECT count(*) AS n FROM ${table}`);
  return rows[0]?.n ?? 0;
};
