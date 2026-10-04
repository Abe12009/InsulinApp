/**
 * The Hermes guard: the app must not depend on globals React Native does not provide.
 *
 * This file exists because of a real crash. `src/ids.ts` called the bare global
 * `crypto.getRandomValues`, which works under Node 19+ (WebCrypto is global) and therefore passed
 * all 140 mobile tests, while Hermes has no `crypto` global at all and threw
 * `ReferenceError: Property 'crypto' doesn't exist` on the first database write - tapping
 * "Save settings".
 *
 * The test environment had a capability the shipping runtime does not. So these tests take the
 * capability away and run the same code, which is the closest thing to a device walk that CI can do.
 *
 * Companion guard: `no-restricted-globals` in eslint.config.js catches the whole class at author
 * time. This file proves the fallback actually works, which a lint rule cannot.
 */

import { openNodeDriver } from '../src/db/node';
import { newId } from '../src/ids';
import { getCurrentParameterSet, migrate, saveParameterSet } from '../src/db/repo';

/** Globals React Native does NOT provide, which Node does. Removing them mimics Hermes. */
const ABSENT_ON_HERMES = ['crypto', 'Buffer', 'structuredClone', 'TextEncoder', 'TextDecoder'] as const;

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('with the globals Hermes lacks removed', () => {
  const saved = new Map<string, unknown>();

  beforeEach(() => {
    for (const name of ABSENT_ON_HERMES) {
      saved.set(name, (globalThis as Record<string, unknown>)[name]);
      delete (globalThis as Record<string, unknown>)[name];
    }
  });

  afterEach(() => {
    for (const [name, value] of saved) {
      (globalThis as Record<string, unknown>)[name] = value;
    }
    saved.clear();
  });

  it('the globals really are gone, so the rest of this file means something', () => {
    for (const name of ABSENT_ON_HERMES) {
      expect((globalThis as Record<string, unknown>)[name]).toBeUndefined();
    }
  });

  it('newId still returns a well-formed v4 uuid', () => {
    const id = newId();
    expect(id).toMatch(UUID_V4);
  });

  it('newId still returns unique ids', () => {
    const ids = new Set(Array.from({ length: 500 }, () => newId()));
    expect(ids.size).toBe(500);
  });

  it('saving settings completes - the exact flow that crashed on the phone', async () => {
    const db = openNodeDriver();
    try {
      await migrate(db);
      const saved = await saveParameterSet(
        db,
        {
          icr: 10,
          isf: 50,
          targetGlucoseMgdl: 110,
          penIncrement: 0.5,
          insulinType: 'rapid',
          iobDurationMinutes: 240,
        },
        Date.UTC(2026, 0, 1, 12, 0, 0),
      );
      expect(saved.version).toBe(1);
      const current = await getCurrentParameterSet(db);
      expect(current?.icr).toBe(10);
    } finally {
      db.close();
    }
  });
});

describe('with every random source removed', () => {
  /**
   * NOTE: these tests must NOT delete `globalThis.expo`. jest-expo's preset lazily mocks
   * `expo-modules-core` with a factory that destructures `globalThis.expo` when something first
   * requires it (setup.js, whose own comment calls it "an invalid dependency chain"), so removing
   * the object makes the whole suite fail to run with "Cannot read properties of undefined
   * (reading 'EventEmitter')". Replacing just the `uuidv4` key is also the more faithful
   * simulation: expo-modules-core is always present, while the native host function may not be.
   */
  const withExpoUuid = (uuidv4: (() => string) | undefined, run: () => void): void => {
    const host = (globalThis as Record<string, unknown>).expo as Record<string, unknown> | undefined;
    const realCrypto = globalThis.crypto;
    const hadKey = host !== undefined && 'uuidv4' in host;
    const realUuid = host?.uuidv4;
    delete (globalThis as Record<string, unknown>).crypto;
    if (host !== undefined) {
      if (uuidv4 === undefined) {
        delete host.uuidv4;
      } else {
        host.uuidv4 = uuidv4;
      }
    }
    try {
      run();
    } finally {
      globalThis.crypto = realCrypto;
      if (host !== undefined) {
        if (hadKey) {
          host.uuidv4 = realUuid;
        } else {
          delete host.uuidv4;
        }
      }
    }
  };

  it('fails loudly rather than degrading to a weak PRNG', () => {
    // Deliberate: these ids are primary keys on clinical rows meant to survive sync, so a silent
    // Math.random() fallback would trade a loud crash for quiet collision risk in the very record
    // that exists to explain a past dose.
    withExpoUuid(undefined, () => {
      expect(() => newId()).toThrow(/no random source/i);
    });
  });

  it('uses the Expo native uuid when that is the only source available', () => {
    withExpoUuid(
      () => 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
      () => {
        expect(newId()).toBe('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee');
      },
    );
  });
});
