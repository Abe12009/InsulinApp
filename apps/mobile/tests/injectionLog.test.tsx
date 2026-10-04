/**
 * The injection log is what the engine's IOB is computed from, so its integrity IS dose safety.
 *
 * The question every test here answers: does the engine see the dose the user actually took?
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import {
  activeInsulinEvents,
  correctInjection,
  countRows,
  latestInjection,
  saveDoseCalculation,
  saveInjection,
} from '../src/db/repo';
import { newId } from '../src/ids';
import type { SqlDriver } from '../src/db/driver';
import { T0, freshDb, nowStamp, renderApp, seedParameters, stampAt } from './helpers';

let db: SqlDriver;
let close: () => void;

beforeEach(async () => {
  const fresh = await freshDb();
  db = fresh.driver;
  close = fresh.close;
});

afterEach(() => close());

/** A real calculation row, so the injections FK has something to point at. */
const aCalculation = async (): Promise<string> => {
  const set = await seedParameters(db);
  const id = newId();
  await saveDoseCalculation(
    db,
    {
      id,
      parameterSetId: set.id,
      glucoseEntryId: null,
      mealId: null,
      engineVersion: '0.0.0',
      engineInputs: {},
      // The suggestion was 4 U - the whole point of the next test is that 4 is NOT what the
      // engine later sees.
      result: {
        kind: 'RECOMMENDATION',
        doseUnits: 4,
        breakdown: {
          foodBolusUnits: 4,
          correctionBolusUnits: 0,
          glucoseAboveTarget: false,
          iobUnits: 0,
          iobDurationMinutes: 240,
          correctionAfterIobUnits: 0,
          iobSubtractedUnits: 0,
          subtotalUnits: 4,
          activityReductionPercent: 0,
          activityReductionUnits: 0,
          preRoundingTotalUnits: 4,
          penIncrementUnits: 0.5,
          roundingAdjustmentUnits: 0,
          totalUnits: 4,
          glucoseAgeMinutes: 0,
          warnings: [],
        },
      },
      calculatedAt: T0,
    },
    T0,
  );
  return id;
};

const log = (units: number, minutesAgo: number, doseCalculationId: string | null = null) =>
  saveInjection(
    db,
    {
      doseCalculationId,
      units,
      insulinType: 'rapid_aspart',
      injected: stampAt(minutesAgo),
    },
    T0,
  );

describe('the engine sees the dose that was actually taken', () => {
  it('uses the logged dose, not the dose that was recommended', async () => {
    // The suggestion was 4 U; the user dialled 10. Only the 10 is a fact about their body.
    const calculationId = await aCalculation();
    await log(10, 30, calculationId);
    const events = await activeInsulinEvents(db, nowStamp(), 240);
    expect(events).toEqual([{ units: 10, startedAt: T0 - 30 * 60_000 }]);
  });

  it('a correction replaces the original, which stays in the table', async () => {
    const id = await log(10, 30);
    const original = await latestInjection(db);
    expect(original?.units).toBe(10);

    await correctInjection(db, original!, { units: 2, injected: stampAt(30) }, T0);

    const events = await activeInsulinEvents(db, nowStamp(), 240);
    expect(events.map((e) => e.units)).toEqual([2]);
    // history is intact: both rows are still there
    expect(await countRows(db, 'injections')).toBe(2);
    const rows = await db.all<{ id: string; units: number; correction_of_id: string | null }>(
      'SELECT id, units, correction_of_id FROM injections ORDER BY units',
    );
    expect(rows.map((r) => r.units)).toEqual([2, 10]);
    expect(rows[0]?.correction_of_id).toBe(id);
  });

  it('a chain of corrections yields only the newest value', async () => {
    await log(10, 30);
    const first = await latestInjection(db);
    await correctInjection(db, first!, { units: 5, injected: stampAt(30) }, T0);
    const second = await latestInjection(db);
    expect(second?.units).toBe(5);
    await correctInjection(db, second!, { units: 2, injected: stampAt(30) }, T0);

    const events = await activeInsulinEvents(db, nowStamp(), 240);
    expect(events.map((e) => e.units)).toEqual([2]);
    expect(await countRows(db, 'injections')).toBe(3);
  });

  it('a corrected TIME moves the dose in or out of the IOB window', async () => {
    // logged as 30 minutes ago, actually taken 6 hours ago - outside a 4 h duration
    await log(6, 30);
    const original = await latestInjection(db);
    await correctInjection(db, original!, { units: 6, injected: stampAt(360) }, T0);

    expect(await activeInsulinEvents(db, nowStamp(), 240)).toEqual([]);
  });

  it('a correction carries the original link to its calculation', async () => {
    const calculationId = await aCalculation();
    await log(10, 30, calculationId);
    const original = await latestInjection(db);
    await correctInjection(db, original!, { units: 2, injected: stampAt(0) }, T0);
    const current = await latestInjection(db);
    // the chain from suggestion to what was actually taken survives the correction
    expect(current?.doseCalculationId).toBe(calculationId);
  });

  it('an injection logged retrospectively counts with its backdated time', async () => {
    await log(4, 90);
    const events = await activeInsulinEvents(db, nowStamp(), 240);
    expect(events).toEqual([{ units: 4, startedAt: T0 - 90 * 60_000 }]);
  });

  it('latestInjection ignores superseded rows', async () => {
    await log(10, 30);
    const original = await latestInjection(db);
    await correctInjection(db, original!, { units: 2, injected: stampAt(30) }, T0);
    expect((await latestInjection(db))?.units).toBe(2);
  });

  it('is null when nothing has been logged', async () => {
    expect(await latestInjection(db)).toBeNull();
  });
});

describe('the glucose screen shows the last injection', () => {
  it('says so when there is nothing logged', async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    expect(screen.getByTestId('injection-log-empty')).toBeOnTheScreen();
    // nothing to correct, so no correction affordance
    expect(screen.queryByTestId('correct-last-injection')).toBeNull();
  });

  it('shows the units and how long ago', async () => {
    await seedParameters(db);
    await log(4.5, 35);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    const summary = screen.getByTestId('last-injection-summary');
    expect(summary).toHaveTextContent('4.5 U', { exact: false });
    expect(summary).toHaveTextContent('35 min ago', { exact: false });
  });
});

describe('correcting an injection through the UI', () => {
  const openCorrection = async () => {
    await seedParameters(db);
    await log(10, 30);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.press(screen.getByTestId('correct-last-injection'));
    await waitFor(() => expect(screen.getByTestId('correct-injection-screen')).toBeOnTheScreen());
  };

  it('writes a correcting row and never edits the original', async () => {
    await openCorrection();
    expect(screen.getByTestId('correction-explainer')).toHaveTextContent('10.0 U', {
      exact: false,
    });

    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '2.5');
    expect(screen.getByTestId('correction-echo')).toHaveTextContent('2.5', { exact: false });
    await fireEvent.press(screen.getByTestId('correction-age-30'));
    await fireEvent.press(screen.getByTestId('save-correction'));

    await waitFor(async () => expect(await countRows(db, 'injections')).toBe(2));
    const events = await activeInsulinEvents(db, nowStamp(), 240);
    expect(events.map((e) => e.units)).toEqual([2.5]);
  });

  it('the correction cannot be saved until both the dose and the time are given', async () => {
    await openCorrection();
    expect(screen.getByTestId('save-correction')).toBeDisabled();
    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '2.5');
    expect(screen.getByTestId('save-correction')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('correction-age-30'));
    expect(screen.getByTestId('save-correction')).toBeEnabled();
  });

  it('rejects a dose that is not a multiple of the pen increment', async () => {
    await openCorrection();
    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '2.3');
    expect(screen.getByTestId('increment-notice')).toBeOnTheScreen();
    expect(screen.getByTestId('save-correction')).toBeDisabled();
  });

  it('cancelling writes nothing', async () => {
    await openCorrection();
    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '2.5');
    await fireEvent.press(screen.getByTestId('cancel-correction'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(await countRows(db, 'injections')).toBe(1);
  });
});

describe('any injection in the window can be corrected, not just the latest', () => {
  /** Three doses on board: 2 U at 30 min, 5 U at 90 min, 9 U at 150 min. */
  const threeOnBoard = async () => {
    await seedParameters(db);
    await log(2, 30);
    await log(5, 90);
    await log(9, 150);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await waitFor(() => expect(screen.getByTestId('injection-log')).toBeOnTheScreen());
  };

  it('lists every injection still inside the insulin-action window', async () => {
    await threeOnBoard();
    expect(screen.getByTestId('last-injection-summary')).toHaveTextContent('2.0 U', {
      exact: false,
    });
    expect(screen.getByTestId('injection-summary-1')).toHaveTextContent('5.0 U', { exact: false });
    expect(screen.getByTestId('injection-summary-2')).toHaveTextContent('9.0 U', { exact: false });
    expect(screen.getByTestId('correct-injection-1')).toBeOnTheScreen();
    expect(screen.getByTestId('correct-injection-2')).toBeOnTheScreen();
  });

  it('correcting the MIDDLE one changes the IOB and leaves the others alone', async () => {
    await threeOnBoard();
    const before = await activeInsulinEvents(db, nowStamp(), 240);
    expect(before.map((e) => e.units)).toEqual([2, 5, 9]);

    await fireEvent.press(screen.getByTestId('correct-injection-1'));
    await waitFor(() => expect(screen.getByTestId('correct-injection-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('correction-explainer')).toHaveTextContent('5.0 U', {
      exact: false,
    });
    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '1');
    await fireEvent.press(screen.getByTestId('correction-age-120'));
    await fireEvent.press(screen.getByTestId('save-correction'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());

    const after = await activeInsulinEvents(db, nowStamp(), 240);
    expect(after.map((e) => e.units).sort((a, b) => a - b)).toEqual([1, 2, 9]);
    // all four rows survive: three originals plus the correction
    expect(await countRows(db, 'injections')).toBe(4);
  });

  it('correcting the OLDEST one also changes the IOB', async () => {
    await threeOnBoard();
    await fireEvent.press(screen.getByTestId('correct-injection-2'));
    await waitFor(() => expect(screen.getByTestId('correction-explainer')).toBeOnTheScreen());
    expect(screen.getByTestId('correction-explainer')).toHaveTextContent('9.0 U', {
      exact: false,
    });
    await fireEvent.changeText(screen.getByTestId('correction-units-input'), '3');
    await fireEvent.press(screen.getByTestId('correction-age-180'));
    await fireEvent.press(screen.getByTestId('save-correction'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());

    const after = await activeInsulinEvents(db, nowStamp(), 240);
    expect(after.map((e) => e.units).sort((a, b) => a - b)).toEqual([2, 3, 5]);
  });

  it('an injection outside the window is not offered for correction', async () => {
    await seedParameters(db);
    await log(4, 30);
    await log(8, 400); // well past a 240-minute duration
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    expect(screen.getByTestId('last-injection-summary')).toHaveTextContent('4.0 U', {
      exact: false,
    });
    expect(screen.queryByTestId('correct-injection-1')).toBeNull();
  });
});

describe('logging an earlier injection through the UI', () => {
  const openEarlier = async () => {
    await seedParameters(db);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.press(screen.getByTestId('log-earlier-injection'));
    await waitFor(() => expect(screen.getByTestId('log-earlier-screen')).toBeOnTheScreen());
  };

  it('stores it with the backdated time and no calculation link', async () => {
    await openEarlier();
    await fireEvent.changeText(screen.getByTestId('earlier-units-input'), '6');
    await fireEvent.press(screen.getByTestId('earlier-age-120'));
    await fireEvent.press(screen.getByTestId('save-earlier'));

    await waitFor(async () => expect(await countRows(db, 'injections')).toBe(1));
    const rows = await db.all<{ units: number; injected_at: number; dose_calculation_id: null }>(
      'SELECT units, injected_at, dose_calculation_id FROM injections',
    );
    expect(rows[0]?.units).toBe(6);
    expect(rows[0]?.injected_at).toBe(T0 - 120 * 60_000);
    expect(rows[0]?.dose_calculation_id).toBeNull();
  });

  it('then appears as the last injection on the glucose screen', async () => {
    await openEarlier();
    await fireEvent.changeText(screen.getByTestId('earlier-units-input'), '6');
    await fireEvent.press(screen.getByTestId('earlier-age-120'));
    await fireEvent.press(screen.getByTestId('save-earlier'));
    await waitFor(() => expect(screen.getByTestId('last-injection-summary')).toBeOnTheScreen());
    expect(screen.getByTestId('last-injection-summary')).toHaveTextContent('6.0 U', {
      exact: false,
    });
  });
});

describe('end to end: a logged dose reduces the next correction', () => {
  it('the breakdown shows IOB from the actual logged injection', async () => {
    await seedParameters(db);
    // 4 U taken two hours ago. The bilinear model keeps 65% of it at the 2 h knee -> 2.6 U.
    await log(4, 120);
    await renderApp(db);
    await waitFor(() => expect(screen.getByTestId('continue-to-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('continue-to-glucose'));
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '300');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('carbs-input'), '0');
    await fireEvent.press(screen.getByTestId('submit-carbs'));
    await waitFor(() => expect(screen.getByTestId('confirm-carbs')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-carbs'));
    await waitFor(() => expect(screen.getByTestId('result-screen')).toBeOnTheScreen());

    // The breakdown is collapsed by default on a recommendation; open it to read the IOB rows.
    await fireEvent.press(screen.getByTestId('breakdown-toggle'));

    expect(screen.getByTestId('breakdown-iobUnits')).toHaveTextContent('2.60', { exact: false });
    expect(screen.getByTestId('breakdown-iobSubtractedUnits')).toHaveTextContent('2.60', {
      exact: false,
    });
  });
});
