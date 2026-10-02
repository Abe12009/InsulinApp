/**
 * Time, from two sources, believing whichever says more time has passed.
 *
 * The engine cannot tell a correct `now` from a wrong one (dosing-engine SR-16), and its README
 * puts time integrity on this layer. A single clock is not enough: each of the two available
 * clocks fails in a different direction.
 *
 *   - the WALL clock (`Date.now()`) jumps when the user, a timezone change or an NTP step moves it
 *   - the MONOTONIC clock (`performance.now()`) cannot jump, but may be suspended while the device
 *     sleeps, in which case it under-reports elapsed time
 *
 * So every instant is stamped with both, and elapsed time is the LARGER of the two differences.
 * Larger is the safe direction: it can only make a reading look more stale and insulin look less
 * active, never the reverse.
 *
 *   (a) monotonic paused in background -> wall wins  -> reading seen as stale    -> refused
 *   (b) wall moved backwards           -> monotonic wins -> reading seen as stale -> refused
 *   (c) wall moved forwards            -> wall wins  -> reading seen as stale    -> refused
 *
 * (c) is a FALSE refusal: the reading may have been fresh. That is the deliberate trade - the app
 * cannot distinguish a jumped clock from an old reading, so it refuses rather than dose.
 *
 * REMAINING LIMIT: `performance.now()` restarts at zero in a new process, so a monotonic stamp is
 * only comparable within the session that wrote it. `bootId` records which session that was;
 * across a restart only the wall clock is available, so a wall clock moved backwards WHILE THE APP
 * WAS CLOSED is undetectable. Documented in the engine README's device-clock section.
 */

import { MAX_READING_AGE_MINUTES } from '@insuliscan/dosing-engine';

/** Beyond this much drift between the two clocks, we say so rather than pick one silently. */
export const MAX_TOLERATED_SKEW_MS = 2 * 60_000;

/** An instant, as seen by both clocks, tagged with the session that observed it. */
export interface Stamp {
  wallMs: number;
  monotonicMs: number;
  bootId: string;
}

export interface Clock {
  /** The current instant from both sources. */
  stamp: () => Stamp;
  /** Wall-clock epoch ms for this instant - what gets stored as a device timestamp. */
  now: () => number;
  /** How far the wall clock has drifted from the monotonic projection since this session began. */
  skewMs: () => number;
  bootId: string;
}

let bootCounter = 0;

export const createClock = (
  wallNow: () => number = Date.now,
  monotonicNow: () => number = () => performance.now(),
  bootId = `boot-${(bootCounter += 1)}-${wallNow()}`,
): Clock => {
  const bootWall = wallNow();
  const bootMonotonic = monotonicNow();
  return {
    bootId,
    stamp: () => ({ wallMs: wallNow(), monotonicMs: monotonicNow(), bootId }),
    now: wallNow,
    skewMs: () => wallNow() - (bootWall + (monotonicNow() - bootMonotonic)),
  };
};

/** The app's clock. Created once, at module load, which is as close to boot as we get. */
export const clock: Clock = createClock();

/** What a stored row carries so its age can be measured from both clocks later. */
export interface StoredStamp {
  wallMs: number;
  monotonicMs: number | null;
  bootId: string | null;
}

/**
 * Elapsed milliseconds since a stamped instant, taking the LARGER of the two clocks.
 *
 * The monotonic reading is only used when the stamp came from this same session; otherwise it is
 * a number from a previous process and means nothing here.
 */
export const elapsedMsSince = (stamp: StoredStamp, now: Stamp): number => {
  const byWall = now.wallMs - stamp.wallMs;
  const byMonotonic =
    stamp.monotonicMs !== null && stamp.bootId === now.bootId
      ? now.monotonicMs - stamp.monotonicMs
      : Number.NEGATIVE_INFINITY;
  return Math.max(byWall, byMonotonic);
};

/** True when both clocks are present and disagree by more than the tolerance. */
export const clockIsUntrustworthy = (c: Clock = clock): boolean =>
  Math.abs(c.skewMs()) > MAX_TOLERATED_SKEW_MS;

/**
 * Would the engine refuse this reading as stale?
 *
 * The limit comes from the engine rather than being re-declared here, so the app cannot drift from
 * the rule it is anticipating.
 */
export const readingIsStale = (stamp: StoredStamp, now: Stamp): boolean =>
  elapsedMsSince(stamp, now) > MAX_READING_AGE_MINUTES * 60_000;

export const minutesBetween = (fromMs: number, toMs: number): number => (toMs - fromMs) / 60_000;

/** "4 min ago" / "just now" - for the age always shown beside a reading. */
export const formatAge = (ageMinutes: number): string => {
  const whole = Math.floor(ageMinutes);
  if (whole < 1) return 'just now';
  if (whole === 1) return '1 min ago';
  return `${whole} min ago`;
};

export { MAX_READING_AGE_MINUTES };
