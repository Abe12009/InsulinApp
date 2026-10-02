/**
 * Storage behaviour, against a real SQLite running the app's own schema and triggers.
 */
import { clockIsUntrustworthy, createClock, formatAge, minutesBetween } from '../src/clock';
import type { SqlDriver } from '../src/db/driver';
import {
  activeInsulinEvents,
  countRows,
  getCurrentParameterSet,
  saveDoseCalculation,
  saveGlucoseEntry,
  saveInjection,
  saveMeal,
} from '../src/db/repo';
import { newId } from '../src/ids';
import { REFUSAL_COPY, WARNING_COPY } from '../src/copy';
import { DEFAULT_PARAMETERS, T0, freshDb, seedParameters } from './helpers';

let db: SqlDriver;
let close: () => void;

beforeEach(async () => {
  const fresh = await freshDb();
  db = fresh.driver;
  close = fresh.close;
});

afterEach(() => close());

describe('parameter sets are versioned, never edited in place', () => {
  it('saving again creates a new version and keeps the old row', async () => {
    const first = await seedParameters(db, { icr: 10 });
    const second = await seedParameters(db, { icr: 12 }, T0 + 60_000);

    expect(first.version).toBe(1);
    expect(second.version).toBe(2);
    expect(await countRows(db, 'parameter_sets')).toBe(2);

    const current = await getCurrentParameterSet(db);
    expect(current?.version).toBe(2);
    expect(current?.icr).toBe(12);

    // the superseded row is untouched
    const rows = await db.all<{ icr: number }>(
      `SELECT s.icr FROM parameter_segments s
         JOIN parameter_sets p ON p.id = s.parameter_set_id WHERE p.version = 1`,
    );
    expect(rows[0]?.icr).toBe(10);
  });

  it('the new version records which one it supersedes', async () => {
    const first = await seedParameters(db);
    await seedParameters(db, { isf: 45 }, T0 + 60_000);
    const rows = await db.all<{ supersedes_id: string | null }>(
      'SELECT supersedes_id FROM parameter_sets WHERE version = 2',
    );
    expect(rows[0]?.supersedes_id).toBe(first.id);
  });

  it('an UPDATE is rejected by the append-only trigger', async () => {
    const set = await seedParameters(db);
    await expect(
      db.run('UPDATE parameter_sets SET insulin_type = ? WHERE id = ?', ['other', set.id]),
    ).rejects.toThrow(/append-only/);
  });

  it('a DELETE is rejected by the append-only trigger', async () => {
    const set = await seedParameters(db);
    await expect(db.run('DELETE FROM parameter_sets WHERE id = ?', [set.id])).rejects.toThrow(
      /append-only/,
    );
  });
});

describe('append-only applies to every clinical table', () => {
  /**
   * Each table needs a ROW before the guard can be observed: the trigger is FOR EACH ROW, so an
   * UPDATE or DELETE that matches nothing is a silent no-op. That is a property of row triggers
   * worth knowing - it is not a hole, because there is nothing to protect.
   */
  const seeders: Record<string, () => Promise<void>> = {
    glucose_entries: async () => {
      await saveGlucoseEntry(db, 180, T0, T0);
    },
    meals: async () => {
      await saveMeal(db, 60, 'keypad', T0);
    },
    injections: async () => {
      await saveInjection(
        db,
        { doseCalculationId: null, units: 4, insulinType: 'a', injectedAt: T0 },
        T0,
      );
    },
    parameter_segments: async () => {
      await seedParameters(db);
    },
    dose_calculations: async () => {
      const set = await seedParameters(db);
      await saveDoseCalculation(
        db,
        {
          id: newId(),
          parameterSetId: set.id,
          glucoseEntryId: null,
          mealId: null,
          engineVersion: '0.0.0',
          engineInputs: {},
          result: {
            kind: 'LOCKOUT',
            reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD',
            protocol: { fastCarbsGrams: 15, retestInMinutes: 15, instruction: 'x' },
          },
          calculatedAt: T0,
        },
        T0,
      );
    },
  };

  it.each(Object.keys(seeders))('%s refuses UPDATE and DELETE on an existing row', async (table) => {
    await seeders[table]?.();
    expect(await countRows(db, table)).toBeGreaterThan(0);
    await expect(db.run(`UPDATE ${table} SET id = id`)).rejects.toThrow(/append-only/);
    await expect(db.run(`DELETE FROM ${table}`)).rejects.toThrow(/append-only/);
  });

  it('an UPDATE matching no rows is a no-op, not an error', async () => {
    // Documented so nobody mistakes this for the guard failing.
    await expect(db.run('UPDATE injections SET units = 1 WHERE id = ?', ['nope'])).resolves
      .toBeUndefined();
  });

  it('a correction is a new row pointing at the original', async () => {
    const original = await saveGlucoseEntry(db, 180, T0, T0);
    const correctedId = newId();
    await db.run(
      `INSERT INTO glucose_entries
         (id, value_mgdl, entered_value, measured_at, recorded_at, correction_of_id)
       VALUES (?, 128, 128, ?, ?, ?)`,
      [correctedId, T0, T0, original.id],
    );
    expect(await countRows(db, 'glucose_entries')).toBe(2);
  });
});

describe('the schema rejects impossible rows, like the server does', () => {
  it('refuses a dose row with no engine version', async () => {
    const set = await seedParameters(db);
    await expect(
      db.run(
        `INSERT INTO dose_calculations
           (id, parameter_set_id, engine_version, engine_inputs, outcome, dose_units,
            breakdown, calculated_at, recorded_at)
         VALUES (?, ?, '', '{}', 'RECOMMENDATION', 7, '{}', ?, ?)`,
        [newId(), set.id, T0, T0],
      ),
    ).rejects.toThrow();
  });

  it('refuses a LOCKOUT row that carries a dose', async () => {
    const set = await seedParameters(db);
    await expect(
      db.run(
        `INSERT INTO dose_calculations
           (id, parameter_set_id, engine_version, engine_inputs, outcome, reason_code,
            dose_units, breakdown, calculated_at, recorded_at)
         VALUES (?, ?, '0.0.0', '{}', 'LOCKOUT', 'GLUCOSE_BELOW_HYPO_THRESHOLD', 7, '{}', ?, ?)`,
        [newId(), set.id, T0, T0],
      ),
    ).rejects.toThrow();
  });

  it('refuses a non-positive injection', async () => {
    await expect(
      saveInjection(db, { doseCalculationId: null, units: 0, insulinType: 'x', injectedAt: T0 }, T0),
    ).rejects.toThrow();
  });

  it('refuses a glucose entry in a unit other than mg/dL', async () => {
    await expect(
      db.run(
        `INSERT INTO glucose_entries
           (id, value_mgdl, entered_value, entered_unit, measured_at, recorded_at)
         VALUES (?, 180, 10, 'mmol_l', ?, ?)`,
        [newId(), T0, T0],
      ),
    ).rejects.toThrow();
  });
});

describe('insulin on board is read from the injection log', () => {
  it('includes injections inside the window and excludes older ones', async () => {
    await saveInjection(
      db,
      { doseCalculationId: null, units: 4, insulinType: 'a', injectedAt: T0 - 60 * 60_000 },
      T0,
    );
    await saveInjection(
      db,
      { doseCalculationId: null, units: 9, insulinType: 'a', injectedAt: T0 - 400 * 60_000 },
      T0,
    );
    const events = await activeInsulinEvents(db, T0, DEFAULT_PARAMETERS.iobDurationMinutes);
    expect(events).toEqual([{ units: 4, startedAt: T0 - 60 * 60_000 }]);
  });

  it('excludes an injection that has been corrected', async () => {
    const id = await saveInjection(
      db,
      { doseCalculationId: null, units: 4, insulinType: 'a', injectedAt: T0 - 60_000 },
      T0,
    );
    await db.run(
      `INSERT INTO injections
         (id, units, insulin_type, injected_at, recorded_at, correction_of_id)
       VALUES (?, 2, 'a', ?, ?, ?)`,
      [newId(), T0 - 60_000, T0, id],
    );
    const events = await activeInsulinEvents(db, T0, 240);
    expect(events.map((e) => e.units)).toEqual([2]);
  });
});

describe('the clock is monotonic and detects wall-clock jumps', () => {
  it('derives timestamps from the monotonic source, not the wall clock', () => {
    let wall = T0;
    let mono = 1000;
    const clock = createClock(
      () => wall,
      () => mono,
    );
    mono += 5_000;
    wall += 60 * 60_000; // the user changes the system time by an hour
    expect(clock.now()).toBe(T0 + 5_000);
    expect(clock.skewMs()).toBe(60 * 60_000 - 5_000);
  });

  it('flags the clock as untrustworthy past the threshold', () => {
    let wall = T0;
    const mono = 0;
    const clock = createClock(
      () => wall,
      () => mono,
    );
    expect(clockIsUntrustworthy(clock)).toBe(false);
    wall += 3 * 60_000;
    expect(clockIsUntrustworthy(clock)).toBe(true);
  });

  it('a small drift is tolerated', () => {
    let wall = T0;
    const clock = createClock(
      () => wall,
      () => 0,
    );
    wall += 30_000;
    expect(clockIsUntrustworthy(clock)).toBe(false);
  });

  it('formats reading age for display', () => {
    expect(formatAge(0.4)).toBe('just now');
    expect(formatAge(1.2)).toBe('1 min ago');
    expect(formatAge(12.9)).toBe('12 min ago');
    expect(minutesBetween(T0, T0 + 120_000)).toBe(2);
  });
});

describe('copy covers every machine code', () => {
  it('every reason code has a title and a fix', () => {
    for (const copy of Object.values(REFUSAL_COPY)) {
      expect(copy.title.length).toBeGreaterThan(10);
      expect(copy.fix.length).toBeGreaterThan(10);
    }
  });

  it('every warning code has a title and a fix', () => {
    for (const copy of Object.values(WARNING_COPY)) {
      expect(copy.title.length).toBeGreaterThan(10);
      expect(copy.fix.length).toBeGreaterThan(10);
    }
  });
});

describe('ids', () => {
  it('generates distinct v4 uuids', () => {
    const ids = new Set(Array.from({ length: 200 }, newId));
    expect(ids.size).toBe(200);
    for (const id of ids) {
      expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    }
  });
});
