/**
 * Test helpers. The database is a real SQLite (node:sqlite) running the app's own schema and
 * triggers, so storage assertions prove something about the app rather than about a mock.
 */
import { fireEvent, render } from '@testing-library/react-native';
import type { RenderResult } from '@testing-library/react-native';

import type { PenIncrement } from '@insuliscan/dosing-engine';

import { AppFlow } from '../App';
import type { AppProps } from '../App';
import type { Clock, Stamp } from '../src/clock';
import { openNodeDriver } from '../src/db/node';
import type { SqlDriver } from '../src/db/driver';
import { migrate, saveParameterSet } from '../src/db/repo';

export const T0 = Date.UTC(2026, 9, 2, 12, 0, 0);

export const TEST_BOOT = 'test-boot';

/** A well-behaved clock frozen at T0 unless the test advances it; both sources move together. */
export const fixedClock = (startMs = T0): Clock & { advance: (ms: number) => void } => {
  let offset = 0;
  return {
    bootId: TEST_BOOT,
    stamp: () => ({ wallMs: startMs + offset, monotonicMs: offset, bootId: TEST_BOOT }),
    now: () => startMs + offset,
    skewMs: () => 0,
    advance: (ms: number) => {
      offset += ms;
    },
  };
};

/** A clock whose wall time has jumped away from the monotonic projection. */
export const skewedClock = (skewMs: number, startMs = T0): Clock => ({
  bootId: TEST_BOOT,
  stamp: () => ({ wallMs: startMs + skewMs, monotonicMs: 0, bootId: TEST_BOOT }),
  now: () => startMs + skewMs,
  skewMs: () => skewMs,
});

/**
 * A clock whose two sources can be moved INDEPENDENTLY, for the scenarios where they disagree.
 *
 * `skewMs()` deliberately reports 0: the skew detector and the conservative-elapsed rule are two
 * separate mechanisms, and these tests isolate the second. In the field both would fire.
 */
export const splitClock = (startMs = T0) => {
  let wall = startMs;
  let monotonic = 0;
  const bootId = TEST_BOOT;
  return {
    bootId,
    stamp: (): Stamp => ({ wallMs: wall, monotonicMs: monotonic, bootId }),
    now: () => wall,
    skewMs: () => 0,
    advanceWall: (ms: number) => {
      wall += ms;
    },
    advanceMonotonic: (ms: number) => {
      monotonic += ms;
    },
    advanceBoth: (ms: number) => {
      wall += ms;
      monotonic += ms;
    },
  };
};

/** The current instant, as the well-behaved test clock sees it. */
export const nowStamp = (startMs = T0): Stamp => ({
  wallMs: startMs,
  monotonicMs: 0,
  bootId: TEST_BOOT,
});

/** An instant `minutesAgo` before T0, consistent on both clocks. */
export const stampAt = (minutesAgo: number, startMs = T0): Stamp => ({
  wallMs: startMs - minutesAgo * 60_000,
  monotonicMs: -minutesAgo * 60_000,
  bootId: TEST_BOOT,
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

/**
 * RNTL 14 renders asynchronously (React 19), so this must be awaited.
 *
 * The app now opens on a home screen. A test that seeded parameters lands there, so this steps
 * through to the settings screen - exactly where every suite used to begin - and the existing
 * `continue-to-glucose` tap then works unchanged. A first run with no stored parameters already
 * renders settings, so the tap is skipped. The home screen itself is covered by tests/home.test.tsx.
 */
/**
 * Renders without stepping anywhere, so a test can describe the screen the app actually opens on.
 * Use `renderApp` for flow tests; use this for the home screen itself.
 */
export const renderAppRaw = (
  driver: SqlDriver,
  overrides: Partial<AppProps> = {},
  clock: Clock = fixedClock(),
): Promise<RenderResult> => render(<AppFlow driver={driver} clock={clock} {...overrides} />);

export const renderApp = async (
  driver: SqlDriver,
  clock: Clock = fixedClock(),
): Promise<RenderResult> => {
  const result = await render(<AppFlow driver={driver} clock={clock} />);
  const openSettings = result.queryByTestId('open-settings');
  if (openSettings !== null) {
    fireEvent.press(openSettings);
  }
  return result;
};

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
