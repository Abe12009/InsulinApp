/**
 * Typed storage operations. Every write is an INSERT - the append-only triggers in schema.ts
 * reject anything else, so "edit" always means "insert a new row".
 */
import type { Breakdown, DoseResult, InsulinEvent, PenIncrement } from '@insuliscan/dosing-engine';

import { elapsedMsSince } from '../clock';
import type { Stamp, StoredStamp } from '../clock';
import { newId } from '../ids';
import type { SqlDriver } from './driver';
import { ADDED_COLUMNS, APPEND_ONLY_TRIGGERS_SQL, SCHEMA_SQL } from './schema';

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
  /** The measurement instant on BOTH clocks, so its age can be bounded conservatively later. */
  measured: StoredStamp;
}

export const migrate = async (db: SqlDriver): Promise<void> => {
  await db.exec(SCHEMA_SQL);
  // Columns added after the first release. Probing table_info is idempotent and works whether the
  // database is brand new (CREATE TABLE already included them) or predates them.
  for (const { table, column, type } of ADDED_COLUMNS) {
    const columns = await db.all<{ name: string }>(`PRAGMA table_info(${table})`);
    if (!columns.some((existing) => existing.name === column)) {
      await db.run(`ALTER TABLE ${table} ADD COLUMN ${column} ${type}`);
    }
  }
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
  measured: Stamp,
  recordedAt: number,
): Promise<GlucoseEntry> => {
  const id = newId();
  await db.run(
    `INSERT INTO glucose_entries
       (id, value_mgdl, entered_value, entered_unit, measured_at, measured_monotonic_ms,
        boot_id, recorded_at)
     VALUES (?, ?, ?, 'mg_dl', ?, ?, ?, ?)`,
    [id, valueMgdl, valueMgdl, measured.wallMs, measured.monotonicMs, measured.bootId, recordedAt],
  );
  return { id, valueMgdl, measured };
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
  args: {
    doseCalculationId: string | null;
    units: number;
    insulinType: string;
    injected: Stamp;
  },
  recordedAt: number,
): Promise<string> => {
  const id = newId();
  await db.run(
    `INSERT INTO injections
       (id, dose_calculation_id, units, insulin_type, injected_at, injected_monotonic_ms,
        boot_id, recorded_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
    [
      id,
      args.doseCalculationId,
      args.units,
      args.insulinType,
      args.injected.wallMs,
      args.injected.monotonicMs,
      args.injected.bootId,
      recordedAt,
    ],
  );
  return id;
};

/**
 * Injections still acting, as the engine's `activeInsulinEvents`. Corrected rows are excluded,
 * matching the server's `current_injections` view.
 *
 * Each event's `startedAt` is rebased onto the CONSERVATIVE age - `now - max(wall, monotonic)` -
 * so the engine's own arithmetic sees whichever clock reports more elapsed time, and therefore the
 * least insulin still active.
 *
 * Elapsed is clamped at >= 0 so a row stamped in the future (a wall clock moved backwards between
 * sessions) becomes "just injected" - the most IOB, the smallest dose - rather than refusing the
 * whole calculation with INSULIN_EVENT_INVALID and leaving the user with nothing.
 */
export const activeInsulinEvents = async (
  db: SqlDriver,
  now: Stamp,
  iobDurationMinutes: number,
): Promise<InsulinEvent[]> => {
  const injections = await currentInjectionsInWindow(db, now, iobDurationMinutes);
  return injections.map((injection) => ({
    units: injection.units,
    startedAt: now.wallMs - Math.max(0, elapsedMsSince(injection.injected, now)),
  }));
};

export interface LoggedInjection {
  id: string;
  units: number;
  insulinType: string;
  /** The injection instant on BOTH clocks. */
  injected: StoredStamp;
  doseCalculationId: string | null;
}

interface InjectionRow {
  id: string;
  units: number;
  insulin_type: string;
  injected_at: number;
  injected_monotonic_ms: number | null;
  boot_id: string | null;
  dose_calculation_id: string | null;
}

const toLoggedInjection = (row: InjectionRow): LoggedInjection => ({
  id: row.id,
  units: row.units,
  insulinType: row.insulin_type,
  injected: {
    wallMs: row.injected_at,
    monotonicMs: row.injected_monotonic_ms,
    bootId: row.boot_id,
  },
  doseCalculationId: row.dose_calculation_id,
});

const CURRENT_INJECTION_COLUMNS =
  'id, units, insulin_type, injected_at, injected_monotonic_ms, boot_id, dose_calculation_id';

/**
 * The most recent injection that nothing corrects - what the user should see as "last injection",
 * and the row a correction would attach to. Same not-superseded rule as `activeInsulinEvents` and
 * as the server's `current_injections` view.
 */
export const latestInjection = async (db: SqlDriver): Promise<LoggedInjection | null> => {
  const rows = await db.all<InjectionRow>(
    `SELECT ${CURRENT_INJECTION_COLUMNS} FROM injections i
      WHERE NOT EXISTS (SELECT 1 FROM injections c WHERE c.correction_of_id = i.id)
      ORDER BY injected_at DESC, recorded_at DESC
      LIMIT 1`,
  );
  const row = rows[0];
  return row ? toLoggedInjection(row) : null;
};

/**
 * Every current injection whose CONSERVATIVE age is still inside the insulin-action window - the
 * set a user may correct, and the set the engine is told about.
 *
 * The SQL pre-filter is deliberately generous (a day) because the wall-clock timestamp may be the
 * wrong one; the real cut is made in TypeScript using the larger of the two clocks.
 */
export const currentInjectionsInWindow = async (
  db: SqlDriver,
  now: Stamp,
  iobDurationMinutes: number,
): Promise<LoggedInjection[]> => {
  const rows = await db.all<InjectionRow>(
    `SELECT ${CURRENT_INJECTION_COLUMNS} FROM injections i
      WHERE injected_at > ?
        AND NOT EXISTS (SELECT 1 FROM injections c WHERE c.correction_of_id = i.id)
      ORDER BY injected_at DESC, recorded_at DESC`,
    [now.wallMs - 24 * 60 * 60_000],
  );
  const windowMs = iobDurationMinutes * 60_000;
  return rows
    .map(toLoggedInjection)
    .filter((injection) => elapsedMsSince(injection.injected, now) < windowMs);
};

export const findInjection = async (
  db: SqlDriver,
  id: string,
): Promise<LoggedInjection | null> => {
  const rows = await db.all<InjectionRow>(
    `SELECT ${CURRENT_INJECTION_COLUMNS} FROM injections WHERE id = ?`,
    [id],
  );
  const row = rows[0];
  return row ? toLoggedInjection(row) : null;
};

/**
 * Readings that have already produced a logged injection, and so must not be dosed on again.
 *
 * DERIVED, not stored: `injections -> dose_calculations.glucose_entry_id` already records which
 * reading a logged dose came from. A separate `consumed_at` column would duplicate that fact and
 * give the two a chance to disagree. ("Log an earlier injection" has no calculation, so it consumes
 * nothing.)
 */
export const consumedReadingIds = async (db: SqlDriver): Promise<string[]> => {
  const rows = await db.all<{ glucose_entry_id: string }>(
    `SELECT DISTINCT d.glucose_entry_id
       FROM injections i
       JOIN dose_calculations d ON d.id = i.dose_calculation_id
      WHERE d.glucose_entry_id IS NOT NULL`,
  );
  return rows.map((row) => row.glucose_entry_id);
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
  corrected: { units: number; injected: Stamp },
  recordedAt: number,
): Promise<string> => {
  const id = newId();
  await db.run(
    `INSERT INTO injections
       (id, dose_calculation_id, units, insulin_type, injected_at, injected_monotonic_ms,
        boot_id, recorded_at, correction_of_id)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    [
      id,
      original.doseCalculationId,
      corrected.units,
      original.insulinType,
      corrected.injected.wallMs,
      corrected.injected.monotonicMs,
      corrected.injected.bootId,
      recordedAt,
      original.id,
    ],
  );
  return id;
};

export const countRows = async (db: SqlDriver, table: string): Promise<number> => {
  const rows = await db.all<{ n: number }>(`SELECT count(*) AS n FROM ${table}`);
  return rows[0]?.n ?? 0;
};
