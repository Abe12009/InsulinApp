/**
 * The home screen.
 *
 * Two things here are behaviour rather than appearance and are the reason this file exists: a first
 * run must not reach home at all (you cannot be offered a dose before a clinician's numbers are
 * stored), and "Scan meal" must say that it does nothing rather than silently doing nothing.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { saveInjection } from '../src/db/repo';
import {
  DOSE_PATTERN,
  T0,
  allText,
  freshDb,
  nowStamp,
  renderApp,
  renderAppRaw,
  seedParameters,
} from './helpers';
import type { TestDb } from './helpers';

describe('home screen', () => {
  let db: TestDb;

  beforeEach(async () => {
    db = await freshDb();
  });

  afterEach(() => {
    db.close();
  });

  it('a first run goes to settings, not home - no parameters means no dosing', async () => {
    await renderApp(db.driver);
    await waitFor(() => expect(screen.getByTestId('icr-input')).toBeOnTheScreen());
    expect(screen.queryByTestId('home-screen')).toBeNull();
    expect(screen.queryByTestId('enter-carbs')).toBeNull();
  });

  it('once parameters exist, the app opens on home', async () => {
    await seedParameters(db.driver);
    // renderApp steps through to settings for the other suites; this opens where the app opens.
    await renderAppRaw(db.driver);
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('prototype-banner')).toBeOnTheScreen();
    expect(screen.getByTestId('enter-carbs')).toBeOnTheScreen();
    expect(screen.getByTestId('open-settings')).toBeOnTheScreen();
  });

  const openHome = async () => {
    await seedParameters(db.driver);
    return openHomeAfterSeed();
  };

  const openHomeAfterSeed = async () => {
    const view = await renderAppRaw(db.driver);
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
    return view;
  };

  it('Scan meal is offered with a standing caveat, not a bare button', async () => {
    await openHome();
    expect(screen.getByTestId('scan-meal')).toBeOnTheScreen();
    // The caveat is always on screen, not revealed by tapping: a photo only ever suggests a number.
    expect(screen.getByTestId('scan-is-a-guess')).toHaveTextContent('type the carbohydrate yourself', {
      exact: false,
    });
  });

  it('Scan meal starts the photo path rather than doing nothing', async () => {
    // The photo path itself is covered end to end in tests/photoFlow.test.tsx; here the only
    // question is whether home actually invokes it.
    await seedParameters(db.driver);
    let captureCalls = 0;
    await renderAppRaw(db.driver, {
      capture: async () => {
        captureCalls += 1;
        return { kind: 'CANCELLED' } as const;
      },
    });
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('scan-meal'));
    await waitFor(() => expect(captureCalls).toBe(1));
  });

  it('shows no active insulin and no history on a clean install', async () => {
    await openHome();
    expect(screen.getByTestId('active-insulin')).toHaveTextContent('0.0');
    expect(screen.getByTestId('history-empty')).toBeOnTheScreen();
  });

  it('shows active insulin summed from the injection log, not from a suggestion', async () => {
    await seedParameters(db.driver);
    await saveInjection(
      db.driver,
      { doseCalculationId: null, units: 4, insulinType: 'rapid', injected: nowStamp() },
      T0,
    );
    await openHomeAfterSeed();
    // 4 U injected at T0, read at T0: the whole dose is still active.
    expect(screen.getByTestId('active-insulin')).toHaveTextContent('4.0');
    expect(screen.queryByTestId('history-empty')).toBeNull();
  });

  it('never shows a dose suggestion on home - only what was actually injected', async () => {
    await seedParameters(db.driver);
    await saveInjection(
      db.driver,
      { doseCalculationId: null, units: 4, insulinType: 'rapid', injected: nowStamp() },
      T0,
    );
    const view = await openHomeAfterSeed();
    // Active insulin and the logged entry are both "4.0 U", which is a record, not advice. What must
    // never appear is a NEW suggested number, so the only dose-shaped text is the logged one.
    const matches = allText(view.toJSON()).match(new RegExp(DOSE_PATTERN, 'gi')) ?? [];
    expect(matches.every((m) => m.includes('4'))).toBe(true);
  });

  it('Enter carbs manually reaches the glucose step', async () => {
    await openHome();
    await fireEvent.press(screen.getByTestId('enter-carbs'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    // Still no prefill: the no-prefill rule survives the new entry point.
    expect(screen.getByTestId('glucose-input')).toHaveProp('value', '');
  });

  it('Therapy settings reaches the settings screen', async () => {
    await openHome();
    await fireEvent.press(screen.getByTestId('open-settings'));
    await waitFor(() => expect(screen.getByTestId('icr-input')).toBeOnTheScreen());
  });
});
