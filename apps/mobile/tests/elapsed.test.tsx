/**
 * The two-clock rule, end to end through the app, plus reading consumption.
 *
 * `splitClock` reports zero skew on purpose: the skew detector and the conservative-elapsed rule
 * are independent mechanisms, and these tests isolate the second. In the field both would fire.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { consumedReadingIds, countRows } from '../src/db/repo';
import type { SqlDriver } from '../src/db/driver';
import { freshDb, renderApp, seedParameters, splitClock } from './helpers';

let db: SqlDriver;
let close: () => void;

beforeEach(async () => {
  const fresh = await freshDb();
  db = fresh.driver;
  close = fresh.close;
});

afterEach(() => close());

/** Glucose 180, "just now", leaving the flow at the carbs screen. */
const toCarbs = async () => {
  // On the first pass we start at setup; on a later pass we are already at glucose entry.
  if (screen.queryByTestId('continue-to-glucose') !== null) {
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
  }
  await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
  await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
  await fireEvent.press(screen.getByTestId('submit-glucose'));
  await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-glucose'));
  await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('age-0'));
  await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
};

const confirmCarbs = async (grams = '60') => {
  await fireEvent.changeText(screen.getByTestId('carbs-input'), grams);
  await fireEvent.press(screen.getByTestId('submit-carbs'));
  await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-carbs'));
};

describe('a reading is judged by whichever clock says more time passed', () => {
  it('(a) the monotonic clock was suspended in the background: still stale', async () => {
    await seedParameters(db);
    const clock = splitClock();
    await renderApp(db, clock);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await toCarbs();

    // Half an hour of wall time; the monotonic clock never ticked because the device slept.
    clock.advanceWall(30 * 60_000);
    await confirmCarbs();

    await waitFor(() => expect(screen.getByTestId('variant-refused')).toBeOnTheScreen());
    expect(screen.getByTestId('refusal-reason')).toHaveTextContent('GLUCOSE_READING_STALE', {
      exact: false,
    });
  });

  it('(b) the wall clock was moved backwards: still stale', async () => {
    await seedParameters(db);
    const clock = splitClock();
    await renderApp(db, clock);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await toCarbs();

    // Thirty real minutes, and then the user sets the clock back two hours.
    clock.advanceMonotonic(30 * 60_000);
    clock.advanceWall(-2 * 60 * 60_000);
    await confirmCarbs();

    await waitFor(() => expect(screen.getByTestId('variant-refused')).toBeOnTheScreen());
    expect(screen.getByTestId('refusal-reason')).toHaveTextContent('GLUCOSE_READING_STALE', {
      exact: false,
    });
  });

  it('(c) the wall clock jumped forwards: refuses, though the reading was fresh', async () => {
    await seedParameters(db);
    const clock = splitClock();
    await renderApp(db, clock);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await toCarbs();

    // Two real minutes. The wall clock jumped five hours; the app cannot tell that from an old
    // reading, so it refuses rather than dose. A false refusal is the price of failing safe.
    clock.advanceMonotonic(2 * 60_000);
    clock.advanceWall(5 * 60 * 60_000);
    await confirmCarbs();

    await waitFor(() => expect(screen.getByTestId('variant-refused')).toBeOnTheScreen());
    expect(screen.getByTestId('refusal-reason')).toHaveTextContent('GLUCOSE_READING_STALE', {
      exact: false,
    });
    expect(screen.queryByTestId('dose-units')).toBeNull();
  });

  it('both clocks advancing together inside the window still doses', async () => {
    await seedParameters(db);
    const clock = splitClock();
    await renderApp(db, clock);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await toCarbs();

    clock.advanceBoth(5 * 60_000);
    await confirmCarbs();

    await waitFor(() => expect(screen.getByTestId('variant-recommendation')).toBeOnTheScreen());
  });
});

describe('a reading is spent once a dose has been injected on it', () => {
  const walkAndInject = async () => {
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await toCarbs();
    await confirmCarbs();
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('injection-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('injection-input'), '7.5');
    await fireEvent.press(screen.getByTestId('log-injection'));
    await waitFor(() => expect(screen.getByTestId('start-over')).toBeOnTheScreen());
  };

  it('the reading that produced the logged dose is reported as consumed', async () => {
    await seedParameters(db);
    await renderApp(db, splitClock());
    await walkAndInject();

    const consumed = await consumedReadingIds(db);
    expect(consumed).toHaveLength(1);
    const entries = await db.all<{ id: string }>('SELECT id FROM glucose_entries');
    expect(consumed[0]).toBe(entries[0]?.id);
  });

  it('a new calculation demands a fresh reading rather than reusing it', async () => {
    await seedParameters(db);
    await renderApp(db, splitClock());
    await walkAndInject();

    await fireEvent.press(screen.getByTestId('start-over'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');

    // Going all the way round again writes a SECOND reading; the first is not reused.
    await toCarbs();
    await confirmCarbs();
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());

    expect(await countRows(db, 'glucose_entries')).toBe(2);
    const used = await db.all<{ glucose_entry_id: string }>(
      'SELECT glucose_entry_id FROM dose_calculations ORDER BY recorded_at',
    );
    expect(used).toHaveLength(2);
    expect(used[0]?.glucose_entry_id).not.toBe(used[1]?.glucose_entry_id);
  });

  it('there is no Back from the logged state that could resurrect it', async () => {
    await seedParameters(db);
    await renderApp(db, splitClock());
    await walkAndInject();
    // The only affordance after logging is starting over - no result, no back-to-carbs.
    expect(screen.queryByTestId('back-to-carbs')).toBeNull();
    expect(screen.queryByTestId('result-screen')).toBeNull();
    expect(screen.queryByTestId('dose-units')).toBeNull();
  });

  it('an injection with no calculation behind it consumes nothing', async () => {
    await seedParameters(db);
    await renderApp(db, splitClock());
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.press(screen.getByTestId('log-earlier-injection'));
    await waitFor(() => expect(screen.getByTestId('earlier-units-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('earlier-units-input'), '6');
    await fireEvent.press(screen.getByTestId('earlier-age-120'));
    await fireEvent.press(screen.getByTestId('save-earlier'));

    await waitFor(async () => expect(await countRows(db, 'injections')).toBe(1));
    expect(await consumedReadingIds(db)).toEqual([]);
  });
});
