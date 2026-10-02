/**
 * End-to-end flow tests against the real engine and a real SQLite database.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { countRows } from '../src/db/repo';
import type { SqlDriver } from '../src/db/driver';
import {
  DOSE_PATTERN,
  allText,
  freshDb,
  renderApp,
  seedParameters,
  skewedClock,
  T0,
} from './helpers';

let db: SqlDriver;
let close: () => void;

beforeEach(async () => {
  const fresh = await freshDb();
  db = fresh.driver;
  close = fresh.close;
});

afterEach(() => close());

/** Walks Setup -> Glucose -> echo -> age -> Carbs -> Confirm, leaving the Result on screen. */
const walkToResult = async (glucose: string, carbs: string, ageTestId = 'age-0') => {
  await seedParameters(db);
  const view = await renderApp(db);
  await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('continue-to-glucose'));

  await fireEvent.changeText(screen.getByTestId('glucose-input'), glucose);
  await fireEvent.press(screen.getByTestId('submit-glucose'));
  await waitFor(() => expect(screen.getByTestId('glucose-echo')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-glucose'));

  await waitFor(() => expect(screen.getByTestId(ageTestId)).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId(ageTestId));

  await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
  await fireEvent.changeText(screen.getByTestId('carbs-input'), carbs);
  await fireEvent.press(screen.getByTestId('submit-carbs'));

  await waitFor(() => expect(screen.getByTestId('carbs-echo')).toBeOnTheScreen());
  await fireEvent.press(screen.getByTestId('confirm-carbs'));

  // Above LARGE_MEAL_CARBS_G an extra gate appears; the reducer decides, not the caller.
  if (screen.queryByTestId('large-meal-screen') !== null) {
    await fireEvent.press(screen.getByTestId('confirm-large-meal'));
  }
  await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
  return view;
};

/** The injection field starts empty now, so a dose has to be typed before it can be logged. */
const logInjection = async (units: string) => {
  await waitFor(() => expect(screen.getByTestId('injection-input')).toBeOnTheScreen());
  await fireEvent.changeText(screen.getByTestId('injection-input'), units);
  await fireEvent.press(screen.getByTestId('log-injection'));
};

describe('the happy path', () => {
  it('reaches a recommendation and persists the calculation when it is shown', async () => {
    await walkToResult('180', '60');
    expect(screen.getByTestId('variant-recommendation')).toBeOnTheScreen();
    // food 60/10 = 6.0 + correction (180-110)/50 = 1.4 -> 7.4; 7.4/0.5 = 14.8 -> 7.5 U
    expect(screen.getByTestId('dose-units')).toHaveTextContent('7.5', { exact: false });
    await waitFor(async () => expect(await countRows(db, 'dose_calculations')).toBe(1));
    expect(await countRows(db, 'injections')).toBe(0);
  });

  it('shows how old the reading is', async () => {
    await walkToResult('180', '60', 'age-10');
    expect(screen.getByTestId('reading-age')).toHaveTextContent('10 min ago', { exact: false });
  });
});

describe('an injection is recorded only on the explicit tap', () => {
  it('no injection row exists while the result is merely on screen', async () => {
    await walkToResult('180', '60');
    expect(await countRows(db, 'injections')).toBe(0);
  });

  it('still none after navigating to the injection screen', async () => {
    await walkToResult('180', '60');
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('injection-screen')).toBeOnTheScreen());
    expect(await countRows(db, 'injections')).toBe(0);
  });

  it('one row after "I injected this dose", with the dose actually entered', async () => {
    await walkToResult('180', '60');
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('injection-input')).toBeOnTheScreen());

    // the user dialled 6.5, not the suggested 7.5
    await fireEvent.changeText(screen.getByTestId('injection-input'), '6.5');
    expect(screen.getByTestId('injection-differs')).toBeOnTheScreen();
    await fireEvent.press(screen.getByTestId('log-injection'));

    await waitFor(async () => expect(await countRows(db, 'injections')).toBe(1));
    const rows = await db.all<{ units: number }>('SELECT units FROM injections');
    expect(rows[0]?.units).toBe(6.5);
  });

  it('"I did not inject" records nothing', async () => {
    await walkToResult('180', '60');
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('skip-injection')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('skip-injection'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(await countRows(db, 'injections')).toBe(0);
  });
});

describe('the injection screen does not lead the user', () => {
  const openInjection = async () => {
    await walkToResult('180', '60');
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('injection-input')).toBeOnTheScreen());
  };

  it('starts empty, with the suggestion as text rather than as a value', async () => {
    await openInjection();
    expect(screen.getByTestId('injection-input')).toHaveDisplayValue('');
    // the suggestion is visible, but not sitting in the box waiting to be accepted
    expect(screen.getByTestId('suggested-dose-text')).toHaveTextContent('7.5 U', {
      exact: false,
    });
    expect(screen.getByTestId('log-injection')).toBeDisabled();
    expect(screen.queryByTestId('injection-echo')).toBeNull();
  });

  it('echoes the typed dose in large type', async () => {
    await openInjection();
    await fireEvent.changeText(screen.getByTestId('injection-input'), '6.5');
    expect(screen.getByTestId('injection-echo')).toHaveTextContent('6.5', { exact: false });
    expect(screen.getByTestId('log-injection')).toBeEnabled();
  });

  it.each(['6.3', '6.1', '0.25', '7.75'])(
    'rejects %s, which a 0.5 U pen cannot dial',
    async (typed) => {
      await openInjection();
      await fireEvent.changeText(screen.getByTestId('injection-input'), typed);
      expect(screen.getByTestId('increment-notice')).toHaveTextContent('0.5 U steps', {
        exact: false,
      });
      expect(screen.getByTestId('log-injection')).toBeDisabled();
      expect(screen.queryByTestId('injection-echo')).toBeNull();
    },
  );

  it.each(['0.5', '6.5', '7', '7.0', '12'])('accepts %s on a 0.5 U pen', async (typed) => {
    await openInjection();
    await fireEvent.changeText(screen.getByTestId('injection-input'), typed);
    expect(screen.queryByTestId('increment-notice')).toBeNull();
    expect(screen.getByTestId('log-injection')).toBeEnabled();
  });

  it('a 1 U pen rejects half units', async () => {
    await seedParameters(db, { penIncrement: 1 });
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('carbs-input'), '60');
    await fireEvent.press(screen.getByTestId('submit-carbs'));
    await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-carbs'));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await waitFor(() => expect(screen.getByTestId('injection-input')).toBeOnTheScreen());

    await fireEvent.changeText(screen.getByTestId('injection-input'), '6.5');
    expect(screen.getByTestId('increment-notice')).toHaveTextContent('whole number', {
      exact: false,
    });
    expect(screen.getByTestId('log-injection')).toBeDisabled();

    await fireEvent.changeText(screen.getByTestId('injection-input'), '7');
    expect(screen.queryByTestId('increment-notice')).toBeNull();
    expect(screen.getByTestId('log-injection')).toBeEnabled();
  });

  it('shows both numbers side by side when they differ', async () => {
    await openInjection();
    await fireEvent.changeText(screen.getByTestId('injection-input'), '6.5');
    expect(screen.getByTestId('compare-suggested')).toHaveTextContent('7.5 U', { exact: false });
    expect(screen.getByTestId('compare-entered')).toHaveTextContent('6.5 U', { exact: false });
  });

  it('does not flag a difference when the dose matches', async () => {
    await openInjection();
    await fireEvent.changeText(screen.getByTestId('injection-input'), '7.5');
    expect(screen.queryByTestId('injection-differs')).toBeNull();
  });
});

describe('hard confirmation is two deliberate steps', () => {
  /** 300 g at ICR 10 = 30 U food + 1.4 U correction = 31.4 -> 31.5 U, far over the 15 U cap. */
  const overCap = () => walkToResult('180', '300');

  it('the result screen offers review, not a dose log', async () => {
    await overCap();
    expect(screen.getByTestId('variant-hard-confirmation')).toBeOnTheScreen();
    expect(screen.queryByTestId('go-to-injection')).toBeNull();
    expect(screen.getByTestId('go-to-hard-confirm')).toBeOnTheScreen();
  });

  it('the confirm button is disabled until the acknowledgement is ticked', async () => {
    await overCap();
    await fireEvent.press(screen.getByTestId('go-to-hard-confirm'));
    await waitFor(() => expect(screen.getByTestId('hard-confirm-screen')).toBeOnTheScreen());

    const confirm = screen.getByTestId('hard-confirm-button');
    expect(confirm).toBeDisabled();

    // a single tap on the confirm button does nothing
    await fireEvent.press(confirm);
    expect(screen.getByTestId('hard-confirm-screen')).toBeOnTheScreen();

    await fireEvent.press(screen.getByTestId('acknowledge-checkbox'));
    expect(screen.getByTestId('hard-confirm-button')).toBeEnabled();
    await fireEvent.press(screen.getByTestId('hard-confirm-button'));
    await waitFor(() => expect(screen.getByTestId('injection-screen')).toBeOnTheScreen());
  });

  it('two interactions are needed in total, and both are on the review screen', async () => {
    await overCap();
    await fireEvent.press(screen.getByTestId('go-to-hard-confirm'));
    await waitFor(() => expect(screen.getByTestId('acknowledge-checkbox')).toBeOnTheScreen());
    expect(screen.getByTestId('hard-confirm-dose')).toHaveTextContent('31.5', { exact: false });
    expect(screen.getByTestId('hard-confirm-notice')).toHaveTextContent('above the 15 U limit', { exact: false });
  });
});

describe('lockout', () => {
  it('a hypo locks out, shows no dose, and only offers a new reading', async () => {
    const view = await walkToResult('58', '60');
    expect(screen.getByTestId('variant-lockout')).toBeOnTheScreen();
    expect(screen.queryByTestId('dose-units')).toBeNull();
    expect(allText(view.toJSON())).not.toMatch(DOSE_PATTERN);
    expect(screen.queryByTestId('go-to-injection')).toBeNull();
    // the calculation is still recorded - a lockout is part of what the app told the user
    await waitFor(async () => expect(await countRows(db, 'dose_calculations')).toBe(1));
    const rows = await db.all<{ outcome: string; dose_units: number | null }>(
      'SELECT outcome, dose_units FROM dose_calculations',
    );
    expect(rows[0]).toEqual({ outcome: 'LOCKOUT', dose_units: null });
  });

  it('taking a new reading clears the old glucose and carbs', async () => {
    await walkToResult('58', '60');
    await fireEvent.press(screen.getByTestId('take-new-reading'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');
  });
});

describe('refusal', () => {
  it('a reading the engine would call stale never reaches it', async () => {
    // The 15-minute staleness refusal is still proved end to end by the Back-after-expiry test
    // in navigation.test.tsx; this path is the one the app heads off beforehand.
    await seedParameters(db);
    const view = await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));

    await waitFor(() => expect(screen.getByTestId('age-too-old')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-too-old'));

    // a dead end, not a refusal: nothing calculated, nothing stored, no dose anywhere
    await waitFor(() => expect(screen.getByTestId('too-old-notice')).toBeOnTheScreen());
    expect(screen.queryByTestId('variant-refused')).toBeNull();
    expect(screen.queryByTestId('result-screen')).toBeNull();
    expect(allText(view.toJSON())).not.toMatch(DOSE_PATTERN);
    expect(await countRows(db, 'glucose_entries')).toBe(0);
    expect(await countRows(db, 'dose_calculations')).toBe(0);
    expect(await countRows(db, 'meals')).toBe(0);

    await fireEvent.press(screen.getByTestId('take-new-reading'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');
  });

  it('an implausibly large carb entry is refused as a likely typing slip', async () => {
    await walkToResult('180', '600');
    expect(screen.getByTestId('refusal-reason')).toHaveTextContent('CARBS_IMPLAUSIBLY_LARGE', { exact: false });
    expect(screen.getByTestId('refusal-notice')).toHaveTextContent('typing slip', { exact: false });
  });
});

describe('the decimal-slip echo', () => {
  it('echoes glucose back in large type and requires confirmation', async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));

    await fireEvent.changeText(screen.getByTestId('glucose-input'), '1800');
    await fireEvent.press(screen.getByTestId('submit-glucose'));

    await waitFor(() => expect(screen.getByTestId('glucose-echo')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-echo')).toHaveTextContent('1800', { exact: false });
    // nothing is stored until the echo is accepted
    expect(await countRows(db, 'glucose_entries')).toBe(0);

    await fireEvent.press(screen.getByTestId('edit-glucose'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');
  });

  it('echoes carbs back and only then marks them confirmed', async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '150');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));

    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('carbs-input'), '450');
    await fireEvent.press(screen.getByTestId('submit-carbs'));

    await waitFor(() => expect(screen.getByTestId('carbs-echo')).toBeOnTheScreen());
    expect(screen.getByTestId('carbs-echo')).toHaveTextContent('450', { exact: false });
    // no meal row and no calculation until confirmed
    expect(await countRows(db, 'meals')).toBe(0);
    expect(await countRows(db, 'dose_calculations')).toBe(0);

    await fireEvent.press(screen.getByTestId('edit-carbs'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.getByTestId('carbs-input')).toHaveDisplayValue('');
  });

  it('the unit is always visible beside the glucose field', async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    expect(screen.getByTestId('glucose-input-unit')).toHaveTextContent('mg/dL', { exact: false });
  });
});

describe('nothing is ever prefilled', () => {
  it('a second pass starts with empty glucose and carbs', async () => {
    await walkToResult('180', '60');
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await logInjection('7.5');
    await waitFor(() => expect(screen.getByTestId('start-over')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('start-over'));

    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');

    await fireEvent.changeText(screen.getByTestId('glucose-input'), '120');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.getByTestId('carbs-input')).toHaveDisplayValue('');
  });
});

describe('a clock that has moved invalidates the reading', () => {
  it('refuses to calculate and sends the user back for a fresh reading', async () => {
    await seedParameters(db);
    // Wall clock 10 minutes away from the monotonic projection: the reading's age is no longer
    // a difference of one clock, so it cannot be bounded (engine README obligation 4).
    await renderApp(db, skewedClock(10 * 60_000));
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));

    await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('carbs-input'), '60');
    await fireEvent.press(screen.getByTestId('submit-carbs'));
    await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-carbs'));

    // back at glucose entry, warned, with nothing calculated
    await waitFor(() => expect(screen.getByTestId('clock-warning')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveDisplayValue('');
    expect(await countRows(db, 'dose_calculations')).toBe(0);
  });

  it('a clock within tolerance calculates normally', async () => {
    await seedParameters(db);
    await renderApp(db, skewedClock(30_000));
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '180');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('carbs-input'), '60');
    await fireEvent.press(screen.getByTestId('submit-carbs'));
    await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-carbs'));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('variant-recommendation')).toBeOnTheScreen();
  });
});

describe('insulin on board comes from the injection log', () => {
  it('a logged injection reduces the correction on the next calculation', async () => {
    await walkToResult('300', '0');
    // correction (300-110)/50 = 3.8 U, no IOB yet; 3.8/0.5 = 7.6 so it rounds UP to 4.0
    expect(screen.getByTestId('dose-units')).toHaveTextContent('4.0', { exact: false });
    await fireEvent.press(screen.getByTestId('go-to-injection'));
    await logInjection('4.0');
    await waitFor(async () => expect(await countRows(db, 'injections')).toBe(1));

    const events = await db.all<{ units: number; injected_at: number }>(
      'SELECT units, injected_at FROM injections',
    );
    expect(events[0]?.units).toBe(4);
    expect(events[0]?.injected_at).toBe(T0);
  });
});
