/**
 * Local SQLite schema, mirroring the API's conventions (docs/adr/0004, docs/adr/0005):
 *
 *   - client-generated UUID text primary keys, so an offline insert needs no round-trip
 *   - the DEVICE timestamp and `recorded_at` (when this app wrote the row) kept separately
 *   - append-only: corrections are new rows with `correction_of_id` set, and UPDATE/DELETE are
 *     refused by a trigger rather than by convention
 *   - `parameter_segments` exists with a single all-day row even though the UI only edits one
 *     schedule, so the shape matches the server and sync has nothing to reconcile later
 *
 * Timestamps are INTEGER epoch ms (SQLite has no timestamptz); JSON payloads are TEXT.
 */

export const SCHEMA_SQL = `
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS profile (
    id            TEXT    PRIMARY KEY,
    sex           TEXT,
    birth_year    INTEGER,
    height_cm     REAL,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS parameter_sets (
    id                     TEXT    PRIMARY KEY,
    version                INTEGER NOT NULL UNIQUE,
    effective_from         INTEGER NOT NULL,
    insulin_type           TEXT    NOT NULL,
    pen_increment          REAL    NOT NULL CHECK (pen_increment IN (0.5, 1.0)),
    iob_duration_minutes   INTEGER NOT NULL CHECK (iob_duration_minutes BETWEEN 180 AND 300),
    iob_model              TEXT    NOT NULL DEFAULT 'bilinear',
    iob_subtraction_policy TEXT    NOT NULL DEFAULT 'correction_only',
    supersedes_id          TEXT    REFERENCES parameter_sets (id),
    recorded_at            INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS parameter_segments (
    id                  TEXT    PRIMARY KEY,
    parameter_set_id    TEXT    NOT NULL REFERENCES parameter_sets (id),
    start_minute        INTEGER NOT NULL CHECK (start_minute >= 0 AND start_minute < 1440),
    end_minute          INTEGER NOT NULL CHECK (end_minute > 0 AND end_minute <= 1440),
    icr                 REAL    NOT NULL CHECK (icr BETWEEN 1 AND 150),
    isf                 REAL    NOT NULL CHECK (isf BETWEEN 5 AND 300),
    target_glucose_mgdl REAL    NOT NULL CHECK (target_glucose_mgdl BETWEEN 70 AND 180),
    CHECK (end_minute > start_minute)
);

CREATE TABLE IF NOT EXISTS glucose_entries (
    id                    TEXT    PRIMARY KEY,
    value_mgdl            REAL    NOT NULL CHECK (value_mgdl BETWEEN 10 AND 1000),
    entered_value         REAL    NOT NULL,
    entered_unit          TEXT    NOT NULL DEFAULT 'mg_dl' CHECK (entered_unit = 'mg_dl'),
    measured_at           INTEGER NOT NULL,
    -- The same instant on the monotonic clock, plus the session that observed it. Elapsed time is
    -- the LARGER of the two clocks' differences; see src/clock.ts.
    measured_monotonic_ms REAL,
    boot_id               TEXT,
    recorded_at           INTEGER NOT NULL,
    correction_of_id      TEXT    REFERENCES glucose_entries (id)
);

CREATE TABLE IF NOT EXISTS meals (
    id                TEXT    PRIMARY KEY,
    confirmed_carbs_g REAL    NOT NULL CHECK (confirmed_carbs_g >= 0),
    confirmed_at      INTEGER NOT NULL,
    eaten_at          INTEGER NOT NULL,
    entry_method      TEXT    NOT NULL CHECK (entry_method IN ('keypad', 'slider')),
    recorded_at       INTEGER NOT NULL,
    correction_of_id  TEXT    REFERENCES meals (id)
);

CREATE TABLE IF NOT EXISTS dose_calculations (
    id                   TEXT    PRIMARY KEY,
    parameter_set_id     TEXT    NOT NULL REFERENCES parameter_sets (id),
    glucose_entry_id     TEXT    REFERENCES glucose_entries (id),
    meal_id              TEXT    REFERENCES meals (id),
    engine_version       TEXT    NOT NULL CHECK (length(trim(engine_version)) > 0),
    engine_inputs        TEXT    NOT NULL,
    outcome              TEXT    NOT NULL CHECK (outcome IN (
                             'RECOMMENDATION', 'REQUIRES_HARD_CONFIRMATION',
                             'LOCKOUT', 'REFUSED')),
    reason_code          TEXT,
    dose_units           REAL,
    breakdown            TEXT,
    warnings             TEXT    NOT NULL DEFAULT '[]',
    calculated_at        INTEGER NOT NULL,
    recorded_at          INTEGER NOT NULL,
    -- Same shape rule as the server: LOCKOUT and REFUSED carry no dose and no breakdown.
    CHECK (
        (outcome = 'RECOMMENDATION'
            AND dose_units IS NOT NULL AND breakdown IS NOT NULL AND reason_code IS NULL)
     OR (outcome = 'REQUIRES_HARD_CONFIRMATION'
            AND dose_units IS NOT NULL AND breakdown IS NOT NULL AND reason_code IS NOT NULL)
     OR (outcome IN ('LOCKOUT', 'REFUSED')
            AND dose_units IS NULL AND breakdown IS NULL AND reason_code IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS injections (
    id                    TEXT    PRIMARY KEY,
    dose_calculation_id   TEXT    REFERENCES dose_calculations (id),
    units                 REAL    NOT NULL CHECK (units > 0 AND units <= 100),
    insulin_type          TEXT    NOT NULL,
    injected_at           INTEGER NOT NULL,
    injected_monotonic_ms REAL,
    boot_id               TEXT,
    recorded_at           INTEGER NOT NULL,
    correction_of_id      TEXT    REFERENCES injections (id)
);

CREATE INDEX IF NOT EXISTS ix_glucose_entries_measured_at
    ON glucose_entries (measured_at DESC);
CREATE INDEX IF NOT EXISTS ix_injections_injected_at ON injections (injected_at DESC);
CREATE INDEX IF NOT EXISTS ix_dose_calculations_calculated_at
    ON dose_calculations (calculated_at DESC);
`;

/** Append-only tables, guarded the same way the server guards them. */
export const APPEND_ONLY_TABLES = [
  'parameter_sets',
  'parameter_segments',
  'glucose_entries',
  'meals',
  'dose_calculations',
  'injections',
] as const;

export const APPEND_ONLY_TRIGGERS_SQL = APPEND_ONLY_TABLES.flatMap((table) => [
  `CREATE TRIGGER IF NOT EXISTS trg_${table}_no_update BEFORE UPDATE ON ${table}
   BEGIN SELECT RAISE(ABORT, '${table} is append-only: insert a correcting row instead'); END;`,
  `CREATE TRIGGER IF NOT EXISTS trg_${table}_no_delete BEFORE DELETE ON ${table}
   BEGIN SELECT RAISE(ABORT, '${table} is append-only: insert a correcting row instead'); END;`,
]).join('\n');

/**
 * Columns added after the first release of this schema.
 *
 * Applied by probing `PRAGMA table_info` rather than by a version ladder: the original schema
 * never set `PRAGMA user_version`, so a pre-existing database is indistinguishable from a fresh one
 * by version alone. Probing is idempotent and handles both.
 */
export const ADDED_COLUMNS: readonly { table: string; column: string; type: string }[] = [
  { table: 'glucose_entries', column: 'measured_monotonic_ms', type: 'REAL' },
  { table: 'glucose_entries', column: 'boot_id', type: 'TEXT' },
  { table: 'injections', column: 'injected_monotonic_ms', type: 'REAL' },
  { table: 'injections', column: 'boot_id', type: 'TEXT' },
];
