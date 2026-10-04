/**
 * Runs the storage parity scenario against the driver CI can reach.
 *
 * This is the node:sqlite half. The expo-sqlite half cannot run here - see "Storage parity" in
 * README.md for the empirical reason and the manual device procedure. The value of this file is
 * that the scenario is a real regression test on one driver, and is ready to point at the other.
 */

import { openNodeDriver } from '../src/db/node';
import { runParityScenario, summariseParity } from './parityScenario';

describe('storage parity scenario, against node:sqlite', () => {
  it('every check passes', async () => {
    const db = openNodeDriver();
    try {
      const checks = await runParityScenario(db);
      // Report all failures at once rather than stopping at the first.
      expect(summariseParity(checks)).toContain('- OK');
      expect(checks.filter((c) => !c.passed)).toStrictEqual([]);
      // A scenario that silently stopped asserting anything would also "pass".
      expect(checks.length).toBeGreaterThanOrEqual(20);
    } finally {
      db.close();
    }
  });

  it('summariseParity names what failed, so a device console is readable', () => {
    const summary = summariseParity([
      { name: 'a', expected: 1, actual: 1, passed: true },
      { name: 'the corrected 4 U is what the engine sees', expected: 4, actual: 6, passed: false },
    ]);
    expect(summary).toContain('1/2 checks passed');
    expect(summary).toContain('FAIL the corrected 4 U is what the engine sees');
    expect(summary).toContain('expected 4, got 6');
    expect(summary).not.toContain('- OK');
  });
});
