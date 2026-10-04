/**
 * One test per variant of the engine's union, plus the rule that matters most: LOCKOUT and
 * REFUSED must never put a dose number on screen.
 *
 * These render the Result screen directly with a hand-built result, so each variant is
 * exercised in isolation. The end-to-end paths are in flow.test.tsx.
 */
import { fireEvent, render, screen } from '@testing-library/react-native';

import type { Breakdown, DoseResult } from '@insuliscan/dosing-engine';

import { ResultScreen } from '../src/screens/ResultScreen';
import { REFUSAL_COPY } from '../src/copy';
import { DOSE_PATTERN, allText } from './helpers';

const breakdown = (over: Partial<Breakdown> = {}): Breakdown => ({
  foodBolusUnits: 6,
  correctionBolusUnits: 1.4,
  glucoseAboveTarget: true,
  iobUnits: 0,
  iobDurationMinutes: 240,
  correctionAfterIobUnits: 1.4,
  iobSubtractedUnits: 0,
  subtotalUnits: 7.4,
  activityReductionPercent: 0,
  activityReductionUnits: 0,
  preRoundingTotalUnits: 7.4,
  penIncrementUnits: 0.5,
  roundingAdjustmentUnits: -0.4,
  totalUnits: 7,
  glucoseAgeMinutes: 3,
  warnings: [],
  ...over,
});

const noop = () => {};

const renderResult = async (result: DoseResult) =>
  render(
    <ResultScreen
      result={result}
      glucoseAgeMinutes={3}
      onLogInjection={noop}
      onHardConfirm={noop}
      onTakeNewReading={noop}
      onBack={noop}
    />,
  );

describe('every union variant renders its own screen', () => {
  it('RECOMMENDATION shows the dose, the breakdown and a way to log an injection', async () => {
    const view = await renderResult({ kind: 'RECOMMENDATION', doseUnits: 7, breakdown: breakdown() });
    expect(screen.getByTestId('variant-recommendation')).toBeOnTheScreen();
    expect(screen.getByTestId('dose-units')).toHaveTextContent('7.0', { exact: false });
    expect(screen.getByTestId('go-to-injection')).toBeOnTheScreen();
    expect(screen.getByTestId('prototype-banner')).toBeOnTheScreen();

    // The breakdown is collapsed by default on a plain recommendation, so the dose is not competing
    // with ten rows of arithmetic. The dose must be readable WITHOUT opening it.
    expect(screen.queryByTestId('breakdown')).toBeNull();
    expect(screen.getByTestId('breakdown-toggle')).toBeOnTheScreen();

    // ...and one tap must still produce the complete breakdown. The arithmetic is hidden, not gone.
    await fireEvent.press(screen.getByTestId('breakdown-toggle'));
    expect(screen.getByTestId('breakdown')).toBeOnTheScreen();
    expect(screen.getByTestId('breakdown-totalUnits')).toBeOnTheScreen();
    await view.unmount();
  });

  it('a hard confirmation shows the breakdown OPEN, because its notice says to read it first', async () => {
    const view = await renderResult({
      kind: 'REQUIRES_HARD_CONFIRMATION',
      reason: 'DOSE_EXCEEDS_SOFT_CAP',
      softCapUnits: 15,
      doseUnits: 18.5,
      breakdown: breakdown({ totalUnits: 18.5 }),
    });
    // Collapsing it here would undercut the two-step confirmation: the cap notice tells the user to
    // read the breakdown, so it must not be behind a tap.
    expect(screen.getByTestId('breakdown')).toBeOnTheScreen();
    expect(screen.getByTestId('breakdown-totalUnits')).toBeOnTheScreen();
    await view.unmount();
  });

  it('REQUIRES_HARD_CONFIRMATION shows the cap and routes only to the review step', async () => {
    await renderResult({
      kind: 'REQUIRES_HARD_CONFIRMATION',
      reason: 'DOSE_EXCEEDS_SOFT_CAP',
      softCapUnits: 15,
      doseUnits: 18.5,
      breakdown: breakdown({ totalUnits: 18.5 }),
    });
    expect(screen.getByTestId('variant-hard-confirmation')).toBeOnTheScreen();
    expect(screen.getByTestId('cap-notice')).toBeOnTheScreen();
    expect(screen.getByTestId('go-to-hard-confirm')).toBeOnTheScreen();
    // there is no direct path to logging an injection from here
    expect(screen.queryByTestId('go-to-injection')).toBeNull();
  });

  it('LOCKOUT shows the hypo protocol and the only way out is a new reading', async () => {
    await renderResult({
      kind: 'LOCKOUT',
      reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD',
      protocol: {
        fastCarbsGrams: 15,
        retestInMinutes: 15,
        instruction: 'Low glucose. Take 15 g of fast-acting carbohydrate…',
      },
    });
    expect(screen.getByTestId('variant-lockout')).toBeOnTheScreen();
    expect(screen.getByTestId('hypo-carbs')).toHaveTextContent('15 g', { exact: false });
    expect(screen.getByTestId('hypo-retest')).toHaveTextContent('15 minutes', { exact: false });
    expect(screen.getByTestId('take-new-reading')).toBeOnTheScreen();
    expect(screen.queryByTestId('go-to-injection')).toBeNull();
    expect(screen.queryByTestId('breakdown')).toBeNull();
  });

  it('REFUSED names the reason in plain language and says how to fix it', async () => {
    await renderResult({
      kind: 'REFUSED',
      reason: 'GLUCOSE_READING_STALE',
      detail: 'glucose reading is older than 15 minutes',
    });
    expect(screen.getByTestId('variant-refused')).toBeOnTheScreen();
    expect(screen.getByTestId('refusal-notice')).toHaveTextContent(
      REFUSAL_COPY.GLUCOSE_READING_STALE.title,
      { exact: false },
    );
    expect(screen.getByTestId('refusal-notice')).toHaveTextContent(
      REFUSAL_COPY.GLUCOSE_READING_STALE.fix,
      { exact: false },
    );
    expect(screen.getByTestId('take-new-reading')).toBeOnTheScreen();
  });
});

describe('LOCKOUT and REFUSED never render a dose number', () => {
  it('LOCKOUT renders no dose, by testID or by text', async () => {
    const view = await renderResult({
      kind: 'LOCKOUT',
      reason: 'GLUCOSE_BELOW_HYPO_THRESHOLD',
      protocol: {
        fastCarbsGrams: 15,
        retestInMinutes: 15,
        instruction: 'Low glucose. Take 15 g of fast-acting carbohydrate, wait 15 minutes.',
      },
    });
    expect(screen.queryByTestId('dose-units')).toBeNull();
    // "15 g" and "15 minutes" are fine; a dose in units is not.
    expect(allText(view.toJSON())).not.toMatch(DOSE_PATTERN);
  });

  it.each(Object.keys(REFUSAL_COPY) as (keyof typeof REFUSAL_COPY)[])(
    'REFUSED:%s renders no dose',
    async (reason) => {
      const view = await renderResult({ kind: 'REFUSED', reason, detail: 'synthetic' });
      expect(screen.queryByTestId('dose-units')).toBeNull();
      expect(allText(view.toJSON())).not.toMatch(DOSE_PATTERN);
    },
  );
});

describe('warnings', () => {
  it('BELOW_TARGET_WITH_IOB is shown in plain language without changing the dose', async () => {
    await renderResult({
      kind: 'RECOMMENDATION',
      doseUnits: 4,
      breakdown: breakdown({ warnings: ['BELOW_TARGET_WITH_IOB'], totalUnits: 4 }),
    });
    const warning = screen.getByTestId('warning-BELOW_TARGET_WITH_IOB');
    expect(warning).toHaveTextContent('below target', { exact: false });
    expect(warning).toHaveTextContent('NOT been reduced', { exact: false });
    expect(screen.getByTestId('dose-units')).toHaveTextContent('4.0', { exact: false });
  });

  it('no warning element is rendered when there are none', async () => {
    await renderResult({ kind: 'RECOMMENDATION', doseUnits: 7, breakdown: breakdown() });
    expect(screen.queryByTestId('warning-BELOW_TARGET_WITH_IOB')).toBeNull();
  });
});
