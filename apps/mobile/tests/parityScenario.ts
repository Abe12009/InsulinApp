/**
 * The injection-log write -> correction -> IOB-read path, as a FRAMEWORK-FREE scenario.
 *
 * Why it is not a test file: this same code has to run in two places that cannot share a test
 * runner. Under Jest it runs against `openNodeDriver` (node:sqlite) in CI. On a real device it runs
 * against `openExpoDriver` (expo-sqlite), which is the driver that actually ships - and no test
 * runner exists there. So it returns FACTS and the caller decides how to assert them.
 *
 * Why this matters: `expo-sqlite` sits in the path of the insulin-on-board calculation
 * (docs/regulatory/risk-matrix.md H-13), and CI exercises `node:sqlite` instead. The component
 * under test is not the component that ships. This scenario is the thing that can be pointed at
 * both of them.
 *
 * See "Storage parity" in README.md for the manual device procedure and for why it cannot run in CI.
 */

import type { Stamp } from '../src/clock';
import type { SqlDriver } from '../src/db/driver';
import {
  activeInsulinEvents,
  correctInjection,
  countRows,
  currentInjectionsInWindow,
  findInjection,
  latestInjection,
  migrate,
  saveInjection,
} from '../src/db/repo';

export interface ParityCheck {
  readonly name: string;
  readonly expected: unknown;
  readonly actual: unknown;
  readonly passed: boolean;
}

const IOB_DURATION_MINUTES = 240;
const MIN = 60_000;

/** A fixed wall clock, so the scenario is deterministic on any device. */
const T0 = Date.UTC(2026, 0, 1, 12, 0, 0);

const stampAt = (wallMs: number, monotonicMs: number, bootId = 'parity-boot'): Stamp => ({
  wallMs,
  monotonicMs,
  bootId,
});

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

/**
 * Runs the path and returns one entry per assertion. Throws only if the DATABASE itself fails,
 * which is the signal that a driver cannot run the app's schema at all.
 *
 * The driver must be freshly opened and empty.
 */
export const runParityScenario = async (db: SqlDriver): Promise<ParityCheck[]> => {
  const checks: ParityCheck[] = [];
  const check = (name: string, expected: unknown, actual: unknown): void => {
    checks.push({ name, expected, actual, passed: same(expected, actual) });
  };

  await migrate(db);
  check('migrate leaves the injections table empty', 0, await countRows(db, 'injections'));

  // --- write ---------------------------------------------------------------------------
  const injectedAt = stampAt(T0, 1_000_000);
  const firstId = await saveInjection(
    db,
    { doseCalculationId: null, units: 6, insulinType: 'rapid', injected: injectedAt },
    T0,
  );
  check('one row after a write', 1, await countRows(db, 'injections'));

  const stored = await findInjection(db, firstId);
  check('the stored units survive the round trip', 6, stored?.units ?? null);
  check('the wall stamp survives the round trip', T0, stored?.injected.wallMs ?? null);
  check('the monotonic stamp survives the round trip', 1_000_000, stored?.injected.monotonicMs ?? null);
  check('the boot id survives the round trip', 'parity-boot', stored?.injected.bootId ?? null);

  // --- IOB read, 60 minutes later -----------------------------------------------------
  const oneHourLater = stampAt(T0 + 60 * MIN, 1_000_000 + 60 * MIN);
  const events = await activeInsulinEvents(db, oneHourLater, IOB_DURATION_MINUTES);
  check('one active event an hour later', 1, events.length);
  check('the active event carries the full 6 U', 6, events[0]?.units ?? null);
  // startedAt is rebased onto the conservative elapsed time, so it is exactly 60 min before now.
  check(
    'startedAt is rebased to the conservative age',
    T0 + 60 * MIN - 60 * MIN,
    events[0]?.startedAt ?? null,
  );

  // --- correction ----------------------------------------------------------------------
  const original = await latestInjection(db);
  check('the latest injection is the one just written', firstId, original?.id ?? null);
  if (original === null) {
    throw new Error('parity scenario cannot continue: latestInjection returned null');
  }

  const correctedId = await correctInjection(
    db,
    original,
    { units: 4, injected: injectedAt },
    T0 + 70 * MIN,
  );
  check('a correction appends rather than updating', 2, await countRows(db, 'injections'));
  check('the original row is untouched', 6, (await findInjection(db, firstId))?.units ?? null);

  // --- IOB read after the correction ---------------------------------------------------
  const afterCorrection = await activeInsulinEvents(db, oneHourLater, IOB_DURATION_MINUTES);
  check('still exactly one active event after a correction', 1, afterCorrection.length);
  check('the corrected 4 U is what the engine sees', 4, afterCorrection[0]?.units ?? null);

  const inWindow = await currentInjectionsInWindow(db, oneHourLater, IOB_DURATION_MINUTES);
  check('the superseded row is excluded from the window', 1, inWindow.length);
  check('the window row is the correction', correctedId, inWindow[0]?.id ?? null);

  // --- the window boundary --------------------------------------------------------------
  const pastWindow = stampAt(T0 + 241 * MIN, 1_000_000 + 241 * MIN);
  check(
    'an injection older than the IOB duration drops out',
    0,
    (await activeInsulinEvents(db, pastWindow, IOB_DURATION_MINUTES)).length,
  );

  // --- append-only enforcement ----------------------------------------------------------
  // The trigger is part of the storage contract, so a driver that silently allows UPDATE is a
  // different driver from the one the safety argument assumes.
  let updateRejected = false;
  try {
    await db.run('UPDATE injections SET units = 99 WHERE id = ?', [firstId]);
  } catch {
    updateRejected = true;
  }
  check('UPDATE on injections is rejected by the trigger', true, updateRejected);

  let deleteRejected = false;
  try {
    await db.run('DELETE FROM injections WHERE id = ?', [firstId]);
  } catch {
    deleteRejected = true;
  }
  check('DELETE on injections is rejected by the trigger', true, deleteRejected);
  check('both rows are still there', 2, await countRows(db, 'injections'));

  return checks;
};

/** A one-line summary, for reading off a device console where no test reporter exists. */
export const summariseParity = (checks: readonly ParityCheck[]): string => {
  const failed = checks.filter((c) => !c.passed);
  const head = `storage parity: ${checks.length - failed.length}/${checks.length} checks passed`;
  if (failed.length === 0) {
    return `${head} - OK`;
  }
  const detail = failed
    .map((c) => `  FAIL ${c.name}: expected ${JSON.stringify(c.expected)}, got ${JSON.stringify(c.actual)}`)
    .join('\n');
  return `${head}\n${detail}`;
};
