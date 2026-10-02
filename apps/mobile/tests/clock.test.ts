/**
 * Elapsed time from two clocks, believing whichever reports more.
 *
 * Each clock fails differently: the wall clock jumps, the monotonic clock can be suspended. Taking
 * the LARGER elapsed value means a reading can only ever look more stale and insulin less active,
 * never the reverse.
 */
import {
  MAX_READING_AGE_MINUTES,
  MAX_TOLERATED_SKEW_MS,
  clockIsUntrustworthy,
  createClock,
  elapsedMsSince,
  formatAge,
  minutesBetween,
  readingIsStale,
} from '../src/clock';
import type { Stamp } from '../src/clock';
import { activeInsulinEvents, saveInjection } from '../src/db/repo';
import type { SqlDriver } from '../src/db/driver';
import { T0, freshDb, nowStamp, stampAt } from './helpers';

const BOOT = 'session-1';

const at = (wallMs: number, monotonicMs: number, bootId = BOOT): Stamp => ({
  wallMs,
  monotonicMs,
  bootId,
});

describe('elapsedMsSince takes the larger of the two clocks', () => {
  it('agrees with both when they agree', () => {
    const stamp = at(T0, 1_000);
    expect(elapsedMsSince(stamp, at(T0 + 60_000, 61_000))).toBe(60_000);
  });

  it('(a) monotonic suspended in the background: the wall clock wins', () => {
    // 30 minutes of wall time; the monotonic clock did not tick while the device slept.
    const stamp = at(T0, 1_000);
    expect(elapsedMsSince(stamp, at(T0 + 30 * 60_000, 1_000))).toBe(30 * 60_000);
  });

  it('(b) wall clock moved backwards: the monotonic clock wins', () => {
    // The user set the clock back two hours; monotonic still says 30 minutes passed.
    const stamp = at(T0, 1_000);
    expect(elapsedMsSince(stamp, at(T0 - 2 * 60 * 60_000, 30 * 60_000 + 1_000))).toBe(30 * 60_000);
  });

  it('(c) wall clock moved forwards: the wall clock wins, overstating the age', () => {
    // Only two minutes really passed, but the wall clock jumped five hours forward.
    const stamp = at(T0, 1_000);
    expect(elapsedMsSince(stamp, at(T0 + 5 * 60 * 60_000, 2 * 60_000 + 1_000))).toBe(
      5 * 60 * 60_000,
    );
  });

  it('ignores a monotonic reading from a different session', () => {
    // performance.now() restarts at zero in a new process, so a stored value from a previous
    // session means nothing. Only the wall clock is usable across a restart.
    const stamp = at(T0, 9_999_999, 'an-older-session');
    expect(elapsedMsSince(stamp, at(T0 + 60_000, 1_000, BOOT))).toBe(60_000);
  });

  it('ignores a missing monotonic reading (a row written before the columns existed)', () => {
    expect(
      elapsedMsSince({ wallMs: T0, monotonicMs: null, bootId: null }, at(T0 + 60_000, 1_000)),
    ).toBe(60_000);
  });
});

describe('readingIsStale uses the conservative elapsed time', () => {
  it.each([
    ['14:59 is fresh', 14 * 60_000 + 59_000, false],
    ['exactly 15:00 is fresh', MAX_READING_AGE_MINUTES * 60_000, false],
    ['15:01 is stale', 15 * 60_000 + 1_000, true],
  ])('%s when both clocks agree', (_name, ageMs, expected) => {
    expect(readingIsStale(at(T0 - ageMs, -ageMs), at(T0, 0))).toBe(expected);
  });

  it('(a) is stale on the wall clock alone, with monotonic frozen', () => {
    const stamp = at(T0, 0);
    expect(readingIsStale(stamp, at(T0 + 30 * 60_000, 0))).toBe(true);
  });

  it('(b) is stale on the monotonic clock alone, with the wall clock moved back', () => {
    const stamp = at(T0, 0);
    expect(readingIsStale(stamp, at(T0 - 60 * 60_000, 30 * 60_000))).toBe(true);
  });

  it('(c) is stale when the wall clock jumps forward, even though it was fresh', () => {
    const stamp = at(T0, 0);
    // Two real minutes; the wall clock says five hours. It refuses - the safe direction.
    expect(readingIsStale(stamp, at(T0 + 5 * 60 * 60_000, 2 * 60_000))).toBe(true);
  });
});

describe('the clock itself', () => {
  it('now() is the wall clock, and stamp() carries both sources', () => {
    let wall = T0;
    let mono = 1_000;
    const clock = createClock(
      () => wall,
      () => mono,
      'fixed-boot',
    );
    mono += 5_000;
    wall += 60 * 60_000; // the user changes the system time by an hour

    // now() is what gets stored as the device timestamp, so it is the wall clock.
    expect(clock.now()).toBe(T0 + 60 * 60_000);
    const stamp = clock.stamp();
    expect(stamp.wallMs).toBe(T0 + 60 * 60_000);
    expect(stamp.monotonicMs).toBe(6_000);
    expect(stamp.bootId).toBe('fixed-boot');
    // and the jump is still detectable on its own
    expect(clock.skewMs()).toBe(60 * 60_000 - 5_000);
  });

  it('flags the clock as untrustworthy past the threshold', () => {
    let wall = T0;
    const clock = createClock(
      () => wall,
      () => 0,
    );
    expect(clockIsUntrustworthy(clock)).toBe(false);
    wall += MAX_TOLERATED_SKEW_MS + 1_000;
    expect(clockIsUntrustworthy(clock)).toBe(true);
  });

  it('tolerates a small drift', () => {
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

describe('IOB events are handed to the engine with conservative ages', () => {
  let db: SqlDriver;
  let close: () => void;

  beforeEach(async () => {
    const fresh = await freshDb();
    db = fresh.driver;
    close = fresh.close;
  });

  afterEach(() => close());

  it('rebases startedAt onto the larger elapsed time', async () => {
    // Logged 30 minutes ago by the wall clock; the monotonic clock says 90.
    await saveInjection(
      db,
      { doseCalculationId: null, units: 4, insulinType: 'a', injected: stampAt(30) },
      T0,
    );
    const now: Stamp = { wallMs: T0, monotonicMs: 60 * 60_000, bootId: stampAt(0).bootId };
    const events = await activeInsulinEvents(db, now, 240);
    // monotonic elapsed = 60 min since the stamp's -30 min => 90 min, which is the larger
    expect(events).toHaveLength(1);
    expect((T0 - (events[0]?.startedAt ?? 0)) / 60_000).toBe(90);
  });

  it('clamps a future-stamped injection to "just now" instead of refusing everything', async () => {
    // A wall clock moved backwards between sessions can leave a row stamped in the future.
    await saveInjection(
      db,
      { doseCalculationId: null, units: 4, insulinType: 'a', injected: stampAt(-30) },
      T0,
    );
    const events = await activeInsulinEvents(db, nowStamp(), 240);
    // Treated as just injected: the most insulin on board, hence the smallest suggested dose.
    expect(events).toEqual([{ units: 4, startedAt: T0 }]);
  });

  it('drops an injection whose conservative age is past the window', async () => {
    await saveInjection(
      db,
      { doseCalculationId: null, units: 4, insulinType: 'a', injected: stampAt(60) },
      T0,
    );
    // wall says 60 min, monotonic says 300 - past a 240-minute duration
    const now: Stamp = { wallMs: T0, monotonicMs: 240 * 60_000, bootId: stampAt(0).bootId };
    expect(await activeInsulinEvents(db, now, 240)).toEqual([]);
  });
});
