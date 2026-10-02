/**
 * Time, from one source.
 *
 * The engine cannot tell a correct `now` from a wrong one (dosing-engine SR-16), and its
 * README puts time integrity on this layer. So every timestamp the app produces comes from a
 * single monotonic reading projected onto the wall clock captured at boot:
 *
 *     timestamp = bootWallClock + (performance.now() - bootMonotonic)
 *
 * `now` and `glucoseTimestamp` are therefore differences of ONE clock, which is obligation 1
 * in the engine README. A user changing the system time, a timezone change or an NTP step
 * moves `Date.now()` but not `performance.now()`, so we can also DETECT that it happened -
 * obligation 4 - and refuse to dose on an age we can no longer bound.
 */

import { MAX_READING_AGE_MINUTES } from '@insuliscan/dosing-engine';

/** Beyond this much drift, reading ages are no longer trustworthy. */
export const MAX_TOLERATED_SKEW_MS = 2 * 60_000;

export interface Clock {
  /** Monotonically-derived epoch ms. Use this for every stored timestamp. */
  now: () => number;
  /**
   * How far `Date.now()` has drifted from the monotonic projection since boot. Non-zero means
   * the wall clock moved under us.
   */
  skewMs: () => number;
}

export const createClock = (
  wallNow: () => number = Date.now,
  monotonicNow: () => number = () => performance.now(),
): Clock => {
  const bootWall = wallNow();
  const bootMonotonic = monotonicNow();
  const project = () => bootWall + (monotonicNow() - bootMonotonic);
  return {
    now: project,
    skewMs: () => wallNow() - project(),
  };
};

/** The app's clock. Created once, at module load, which is as close to boot as we get. */
export const clock: Clock = createClock();

/**
 * True when the wall clock has moved enough that a reading's age cannot be trusted.
 *
 * Note what this does NOT cover: skew that existed before the app started. Nothing on the
 * device can detect that, which is why the reading's age is always on screen for the user to
 * sanity-check.
 */
export const clockIsUntrustworthy = (c: Clock = clock): boolean =>
  Math.abs(c.skewMs()) > MAX_TOLERATED_SKEW_MS;

export const minutesBetween = (fromMs: number, toMs: number): number =>
  (toMs - fromMs) / 60_000;

/** "4 min ago" / "just now" - for the age always shown beside a glucose reading. */
export const formatAge = (ageMinutes: number): string => {
  const whole = Math.floor(ageMinutes);
  if (whole < 1) return 'just now';
  if (whole === 1) return '1 min ago';
  return `${whole} min ago`;
};

/**
 * Would the engine refuse this reading as stale?
 *
 * The limit is imported from the engine rather than re-declared, so the app cannot drift from the
 * rule it is meant to anticipate. Used for two things: refusing to offer a reading the engine
 * would reject, and expiring an abandoned draft.
 */
export const readingIsStale = (measuredAtMs: number, nowMs: number): boolean =>
  minutesBetween(measuredAtMs, nowMs) > MAX_READING_AGE_MINUTES;

export { MAX_READING_AGE_MINUTES };
