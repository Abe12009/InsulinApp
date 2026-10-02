/**
 * Test helpers. The database is a real SQLite (node:sqlite) running the app's own schema and
 * triggers, so storage assertions prove something about the app rather than about a mock.
 */
import { render } from '@testing-library/react-native';
import type { RenderResult } from '@testing-library/react-native';

import type { PenIncrement } from '@insuliscan/dosing-engine';

import { AppFlow } from '../App';
import type { Clock } from '../src/clock';
import { openNodeDriver } from '../src/db/node';
import type { SqlDriver } from '../src/db/driver';
import { migrate, saveParameterSet } from '../src/db/repo';

export const T0 = Date.UTC(2026, 9, 2, 12, 0, 0);

/** A clock frozen at T0 unless the test advances it. */
export const fixedClock = (startMs = T0): Clock & { advance: (ms: number) => void } => {
  let offset = 0;
  return {
    now: () => startMs + offset,
    skewMs: () => 0,
    advance: (ms: number) => {
      offset += ms;
    },
  };
};

/** A clock whose wall time has jumped away from the monotonic projection. */
export const skewedClock = (skewMs: number, startMs = T0): Clock => ({
  now: () => startMs,
  skewMs: () => skewMs,
});

export interface TestDb {
  driver: SqlDriver;
  close: () => void;
}

export const freshDb = async (): Promise<TestDb> => {
  const driver = openNodeDriver();
  await migrate(driver);
  return { driver, close: driver.close };
};

export interface SeedParameters {
  icr: number;
  isf: number;
  targetGlucoseMgdl: number;
  penIncrement: PenIncrement;
  insulinType: string;
  iobDurationMinutes: number;
}

export const DEFAULT_PARAMETERS: SeedParameters = {
  icr: 10,
  isf: 50,
  targetGlucoseMgdl: 110,
  penIncrement: 0.5,
  insulinType: 'rapid_aspart',
  iobDurationMinutes: 240,
};

export const seedParameters = async (
  driver: SqlDriver,
  overrides: Partial<SeedParameters> = {},
  now = T0,
) => saveParameterSet(driver, { ...DEFAULT_PARAMETERS, ...overrides }, now);

/** RNTL 14 renders asynchronously (React 19), so this must be awaited. */
export const renderApp = (driver: SqlDriver, clock: Clock = fixedClock()): Promise<RenderResult> =>
  render(<AppFlow driver={driver} clock={clock} />);

type JsonNode = { children?: unknown } | string | null | undefined;

/**
 * Every text node currently rendered, flattened - for the "no dose number anywhere"
 * assertions. Walks the rendered JSON tree rather than the instance tree, which keeps it
 * independent of how deeply the components nest.
 */
export const allText = (tree: unknown): string => {
  const found: string[] = [];
  const walk = (node: JsonNode | unknown): void => {
    if (typeof node === 'string') {
      found.push(node);
      return;
    }
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (node !== null && typeof node === 'object' && 'children' in node) {
      walk((node as { children?: unknown }).children);
    }
  };
  walk(tree);
  return found.join(' | ');
};

/**
 * Matches an insulin dose: a number followed by a unit marker. Deliberately NOT "any digit" -
 * the hypo protocol legitimately says "15 g" and "15 minutes", which are not doses.
 */
export const DOSE_PATTERN = /\d+(\.\d+)?\s*(U\b|units)/i;
