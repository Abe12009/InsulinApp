/**
 * Navigation and state safety: a stale verdict must never be on screen, and an abandoned draft
 * must not come back usable.
 */
import { AppState } from 'react-native';
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { MAX_READING_AGE_MINUTES, readingIsStale } from '../src/clock';
import { countRows } from '../src/db/repo';
import type { SqlDriver } from '../src/db/driver';
import { LARGE_MEAL_CARBS_G } from '../src/thresholds';
import { fixedClock, freshDb, nowStamp, renderApp, seedParameters, stampAt } from './helpers';

let db: SqlDriver;
let close: () => void;

beforeEach(async () => {
  const fresh = await freshDb();
  db = fresh.driver;
  close = fresh.close;
});

afterEach(() => {
  close();
  jest.restoreAllMocks();
});

const toAge = async () => {
  await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('continue-to-glucose'));
  await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
  await fireEvent.press(screen.getByTestId('submit-glucose'));
  await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-glucose'));
  await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
};

const enterCarbs = async (grams: string) => {
  await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
  await fireEvent.changeText(screen.getByTestId('carbs-input'), grams);
  await fireEvent.press(screen.getByTestId('submit-carbs'));
  await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-carbs'));
};

const walk = async (grams: string) => {
  await toAge();
  await fireEvent.press(screen.getByTestId('age-0'));
  await enterCarbs(grams);
  if (screen.queryByTestId('large-meal-screen') !== null) {
    await fireEvent.press(screen.getByTestId('confirm-large-meal'));
  }
  await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
};

// --------------------------------------------------------------------------------------
// The large-meal gate
// --------------------------------------------------------------------------------------

describe('the large-meal gate', () => {
  it(`${LARGE_MEAL_CARBS_G} g goes straight through`, async () => {
    await seedParameters(db);
    await renderApp(db);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await enterCarbs(String(LARGE_MEAL_CARBS_G));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    expect(screen.queryByTestId('large-meal-screen')).toBeNull();
  });

  it(`${LARGE_MEAL_CARBS_G + 1} g requires the extra confirmation`, async () => {
    await seedParameters(db);
    await renderApp(db);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await enterCarbs(String(LARGE_MEAL_CARBS_G + 1));

    await waitFor(() => expect(screen.getByTestId('large-meal-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('large-meal-echo')).toHaveTextContent('151', { exact: false });
    expect(screen.getByTestId('large-meal-notice')).toHaveTextContent('151 g', { exact: false });
  });

  it('cannot be skipped: no result and no calculation until it is confirmed', async () => {
    await seedParameters(db);
    await renderApp(db);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await enterCarbs('300');

    await waitFor(() => expect(screen.getByTestId('large-meal-screen')).toBeOnTheScreen());
    // the normal confirmation has already been given, and it was not enough
    expect(screen.queryByTestId('result-screen')).toBeNull();
    expect(screen.queryByTestId('dose-units')).toBeNull();
    expect(await countRows(db, 'dose_calculations')).toBe(0);

    await fireEvent.press(screen.getByTestId('confirm-large-meal'));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    await waitFor(async () => expect(await countRows(db, 'dose_calculations')).toBe(1));
  });

  it('editing from the gate returns to an empty carbs field', async () => {
    await seedParameters(db);
    await renderApp(db);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await enterCarbs('300');
    await waitFor(() => expect(screen.getByTestId('large-meal-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('edit-large-meal'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.getByTestId('carbs-input')).toHaveDisplayValue('');
  });
});

// --------------------------------------------------------------------------------------
// Back-navigation
// --------------------------------------------------------------------------------------

describe('going back never leaves a stale result on screen', () => {
  it('from a recommendation: the result is gone and the carbs are cleared', async () => {
    await seedParameters(db);
    await renderApp(db);
    await walk('60');
    expect(screen.getByTestId('dose-units')).toHaveTextContent('7.5', { exact: false });

    await fireEvent.press(screen.getByTestId('back-to-carbs'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.queryByTestId('result-screen')).toBeNull();
    expect(screen.queryByTestId('dose-units')).toBeNull();
    expect(screen.getByTestId('carbs-input')).toHaveDisplayValue('');
  });

  it('from a hard confirmation: the same, and the acknowledgement resets', async () => {
    await seedParameters(db);
    await renderApp(db);
    await walk('300');
    await fireEvent.press(screen.getByTestId('go-to-hard-confirm'));
    await waitFor(() => expect(screen.getByTestId('acknowledge-checkbox')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('acknowledge-checkbox'));
    expect(screen.getByTestId('hard-confirm-button')).toBeEnabled();

    await fireEvent.press(screen.getByTestId('back-to-carbs'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());

    // forward again: the acknowledgement must be asked for afresh
    await enterCarbs('300');
    await fireEvent.press(screen.getByTestId('confirm-large-meal'));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('go-to-hard-confirm'));
    await waitFor(() => expect(screen.getByTestId('hard-confirm-button')).toBeOnTheScreen());
    expect(screen.getByTestId('hard-confirm-button')).toBeDisabled();
  });

  it('from a lockout: back is allowed but still cannot produce a dose', async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '58');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await enterCarbs('60');
    await waitFor(() => expect(screen.getByTestId('variant-lockout')).toBeOnTheScreen());

    await fireEvent.press(screen.getByTestId('back-to-carbs'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.queryByTestId('variant-lockout')).toBeNull();

    // Back is not an escape hatch: the glucose is still low, so it locks out again.
    await enterCarbs('20');
    await waitFor(() => expect(screen.getByTestId('variant-lockout')).toBeOnTheScreen());
    expect(screen.queryByTestId('dose-units')).toBeNull();
  });

  it('going back and forward recomputes from the new carbs', async () => {
    await seedParameters(db);
    await renderApp(db);
    await walk('60');
    expect(screen.getByTestId('dose-units')).toHaveTextContent('7.5', { exact: false });

    await fireEvent.press(screen.getByTestId('back-to-carbs'));
    await enterCarbs('30');
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());

    // food 30/10 = 3.0 + correction 1.4 = 4.4 -> 4.5 U, a genuinely new number
    expect(screen.getByTestId('dose-units')).toHaveTextContent('4.5', { exact: false });
    // and a second calculation was recorded rather than the first being rewritten
    await waitFor(async () => expect(await countRows(db, 'dose_calculations')).toBe(2));
    expect(await countRows(db, 'meals')).toBe(2);
  });

  it('a reading that goes stale while the user deliberates is refused on recompute', async () => {
    await seedParameters(db);
    const clock = fixedClock();
    await renderApp(db, clock);
    await walk('60');
    expect(screen.getByTestId('variant-recommendation')).toBeOnTheScreen();

    await fireEvent.press(screen.getByTestId('back-to-carbs'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());

    // the user thinks about it for twenty minutes
    clock.advance(20 * 60_000);
    await enterCarbs('60');
    await waitFor(() => expect(screen.getByTestId('variant-refused')).toBeOnTheScreen());
    expect(screen.getByTestId('refusal-reason')).toHaveTextContent('GLUCOSE_READING_STALE', {
      exact: false,
    });
    // the kept reading bought convenience, not a bypass
    expect(screen.queryByTestId('dose-units')).toBeNull();
  });
});

// --------------------------------------------------------------------------------------
// Draft expiry
// --------------------------------------------------------------------------------------

describe('readingIsStale matches the engine boundary', () => {
  it.each([
    ['14:59 is fresh', 14 * 60_000 + 59_000, false],
    ['exactly 15:00 is fresh', MAX_READING_AGE_MINUTES * 60_000, false],
    ['15:01 is stale', 15 * 60_000 + 1_000, true],
  ])('%s', (_name, ageMs, expected) => {
    expect(readingIsStale(stampAt(ageMs / 60_000), nowStamp())).toBe(expected);
  });
});

describe('an abandoned draft expires', () => {
  it('coming back after more than 15 minutes discards the reading', async () => {
    const listeners: ((state: string) => void)[] = [];
    jest.spyOn(AppState, 'addEventListener').mockImplementation(((
      _event: string,
      handler: (state: string) => void,
    ) => {
      listeners.push(handler);
      return { remove: () => {} };
    }) as unknown as typeof AppState.addEventListener);

    await seedParameters(db);
    const clock = fixedClock();
    await renderApp(db, clock);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());

    // phone goes in a pocket for half an hour, then comes back
    clock.advance(30 * 60_000);
    for (const handler of listeners) handler('active');

    await waitFor(() => expect(screen.getByTestId('draft-expired')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');
    expect(screen.queryByTestId('carbs-input')).toBeNull();
  });

  it('coming back within the window leaves the draft alone', async () => {
    const listeners: ((state: string) => void)[] = [];
    jest.spyOn(AppState, 'addEventListener').mockImplementation(((
      _event: string,
      handler: (state: string) => void,
    ) => {
      listeners.push(handler);
      return { remove: () => {} };
    }) as unknown as typeof AppState.addEventListener);

    await seedParameters(db);
    const clock = fixedClock();
    await renderApp(db, clock);
    await toAge();
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());

    clock.advance(5 * 60_000);
    for (const handler of listeners) handler('active');

    expect(screen.getByTestId('carbs-input')).toBeOnTheScreen();
    expect(screen.queryByTestId('draft-expired')).toBeNull();
  });

  it('a background event while no reading is held does nothing', async () => {
    const listeners: ((state: string) => void)[] = [];
    jest.spyOn(AppState, 'addEventListener').mockImplementation(((
      _event: string,
      handler: (state: string) => void,
    ) => {
      listeners.push(handler);
      return { remove: () => {} };
    }) as unknown as typeof AppState.addEventListener);

    await seedParameters(db);
    const clock = fixedClock();
    await renderApp(db, clock);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());

    clock.advance(60 * 60_000);
    for (const handler of listeners) handler('active');
    for (const handler of listeners) handler('background');

    expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen();
  });
});
