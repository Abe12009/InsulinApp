/**
 * The photo path, end to end, with a mocked camera and a mocked estimator.
 *
 * **No camera and no network are involved.** `expo-image-picker` and `expo-image-manipulator` are
 * native modules and the backend is a server; both are injected as `AppProps`, which is the only
 * reason every variant below is reachable from a test.
 *
 * The question this file answers is not "does the model work" - nothing here can answer that. It is
 * "does every possible answer from the model, including no answer and a broken answer, leave the user
 * able to get a dose". That is a question about this app, and it is testable.
 */

import { fireEvent, screen, waitFor } from '@testing-library/react-native';

import { parseEstimateResponse, requestEstimate, type EstimateResult } from '../src/estimate';
import { DOSE_PATTERN, allText, freshDb, renderAppRaw, seedParameters } from './helpers';
import type { TestDb } from './helpers';

const PHOTO = { kind: 'PHOTO', uri: 'file:///tmp/stripped-meal.jpg' } as const;

/** The same shape the API tests use, so a contract drift fails on one side or the other. */
const wireEstimate = (over: Record<string, unknown> = {}) => ({
  kind: 'ESTIMATE',
  items: [
    {
      label: 'khobz (semolina round)',
      quantity: '2 rounds',
      carbs: { low_g: 40, central_g: 52, high_g: 64 },
      confidence: 0.7,
      basis: 'user_count',
    },
    {
      label: 'tagine with potato',
      quantity: '1 plate',
      carbs: { low_g: 25, central_g: 38, high_g: 55 },
      confidence: 0.5,
      basis: 'model_estimate',
    },
  ],
  total: { low_g: 65, central_g: 90, high_g: 119 },
  confidence: 0.6,
  model_version: 'fake-vision-v0',
  ...over,
});

const estimateOf = (over: Record<string, unknown> = {}): EstimateResult => {
  const parsed = parseEstimateResponse(wireEstimate(over));
  if (parsed.kind !== 'ESTIMATE') throw new Error('fixture should be a valid estimate');
  return parsed;
};

describe('photo path', () => {
  let db: TestDb;

  beforeEach(async () => {
    db = await freshDb();
    await seedParameters(db.driver, { icr: 10 });
  });

  afterEach(() => {
    db.close();
  });

  const start = async (overrides: Parameters<typeof renderAppRaw>[1]) => {
    const view = await renderAppRaw(db.driver, overrides);
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('scan-meal'));
    return view;
  };

  // -------------------------------------------------------------------------------------------
  // The happy path
  // -------------------------------------------------------------------------------------------

  it('an ESTIMATE reaches the review screen with its items', async () => {
    await start({ capture: async () => PHOTO, estimate: async () => estimateOf() });
    await waitFor(() => expect(screen.getByTestId('review-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('review-item-0')).toBeOnTheScreen();
    expect(screen.getByTestId('review-item-1')).toBeOnTheScreen();
    expect(screen.getByTestId('review-total-range')).toHaveTextContent('65', { exact: false });
    expect(screen.getByTestId('prototype-banner')).toBeOnTheScreen();
  });

  it('the estimate is passed the user own carb ratio, not a default', async () => {
    let seenIcr: number | null = null;
    await start({
      capture: async () => PHOTO,
      estimate: async ({ icr }) => {
        seenIcr = icr;
        return estimateOf();
      },
    });
    await waitFor(() => expect(seenIcr).toBe(10));
  });

  it('the stripped photo uri is what gets sent, not an original', async () => {
    let seenUri: string | null = null;
    await start({
      capture: async () => PHOTO,
      estimate: async ({ photoUri }) => {
        seenUri = photoUri;
        return estimateOf();
      },
    });
    await waitFor(() => expect(seenUri).toBe('file:///tmp/stripped-meal.jpg'));
  });

  // -------------------------------------------------------------------------------------------
  // Every non-estimate outcome goes to manual entry
  // -------------------------------------------------------------------------------------------

  const unavailableReasons = [
    ['LOW_CONFIDENCE from the model', 'CONFIDENCE_BELOW_THRESHOLD'],
    ['UNRECOGNIZED - no food found', 'NO_FOOD_DETECTED'],
    ['too dark', 'TOO_DARK'],
    ['model output failed the contract', 'MODEL_OUTPUT_INVALID'],
    ['the service was unreachable', 'MODEL_UNAVAILABLE'],
    ['a timeout', 'UNREACHABLE'],
    ['no backend configured', 'NOT_CONFIGURED'],
    ['an HTTP 503', 'HTTP_503'],
    ['an HTTP 415', 'HTTP_415'],
    ['an HTTP 413', 'HTTP_413'],
  ] as const;

  it.each(unavailableReasons)('%s goes straight to the carbs keypad', async (_name, reason) => {
    await start({
      capture: async () => PHOTO,
      estimate: async () => ({ kind: 'UNAVAILABLE', reason }),
    });
    // The destination is the path that always worked, with no error dialog on the way.
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.queryByTestId('review-screen')).toBeNull();
  });

  it('a failure never shows a dose number anywhere', async () => {
    const view = await start({
      capture: async () => PHOTO,
      estimate: async () => ({ kind: 'UNAVAILABLE', reason: 'MODEL_OUTPUT_INVALID' }),
    });
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(allText(view.toJSON())).not.toMatch(DOSE_PATTERN);
  });

  // -------------------------------------------------------------------------------------------
  // Camera outcomes
  // -------------------------------------------------------------------------------------------

  it('a denied permission reaches a screen that offers manual entry', async () => {
    await start({
      capture: async () => ({ kind: 'PERMISSION_DENIED', canAskAgain: true }),
      estimate: async () => estimateOf(),
    });
    await waitFor(() => expect(screen.getByTestId('photo-denied-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('photo-denied-manual-entry')).toBeOnTheScreen();
    // Permission denial must never be a dead end.
    await fireEvent.press(screen.getByTestId('photo-denied-manual-entry'));
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
  });

  it('a permanently denied permission stops offering to retry and points at settings', async () => {
    await start({
      capture: async () => ({ kind: 'PERMISSION_DENIED', canAskAgain: false }),
      estimate: async () => estimateOf(),
    });
    await waitFor(() => expect(screen.getByTestId('photo-denied-screen')).toBeOnTheScreen());
    expect(screen.queryByTestId('photo-denied-retry')).toBeNull();
    expect(screen.getByTestId('photo-denied-settings-hint')).toHaveTextContent('phone settings', {
      exact: false,
    });
  });

  it('an unavailable camera is reported without blaming the user', async () => {
    await start({
      capture: async () => ({ kind: 'UNAVAILABLE', detail: 'no camera on this device' }),
      estimate: async () => estimateOf(),
    });
    await waitFor(() => expect(screen.getByTestId('photo-denied-screen')).toBeOnTheScreen());
    expect(screen.getByTestId('photo-denied-reason')).toHaveTextContent('went wrong', {
      exact: false,
    });
  });

  it('cancelling the camera returns home silently', async () => {
    await start({ capture: async () => ({ kind: 'CANCELLED' }), estimate: async () => estimateOf() });
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
    expect(screen.queryByTestId('photo-denied-screen')).toBeNull();
  });

  it('a failed metadata strip is treated as unavailable, never sent anyway', async () => {
    // The one outcome photo.ts exists to prevent: an unstripped photo being uploaded.
    let estimateCalls = 0;
    await start({
      capture: async () => ({ kind: 'UNAVAILABLE', detail: 'could not strip metadata: boom' }),
      estimate: async () => {
        estimateCalls += 1;
        return estimateOf();
      },
    });
    await waitFor(() => expect(screen.getByTestId('photo-denied-screen')).toBeOnTheScreen());
    expect(estimateCalls).toBe(0);
  });

  // -------------------------------------------------------------------------------------------
  // The engine contract
  // -------------------------------------------------------------------------------------------

  it('review leads to an EMPTY carbs field - nothing is carried forward', async () => {
    await start({ capture: async () => PHOTO, estimate: async () => estimateOf() });
    await waitFor(() => expect(screen.getByTestId('review-screen')).toBeOnTheScreen());

    for (const index of [0, 1]) {
      await fireEvent.press(screen.getByTestId(`review-item-${index}-ack`));
    }
    await fireEvent.press(screen.getByTestId('review-continue'));

    // Straight into the normal flow, starting at the glucose step with nothing prefilled.
    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    expect(screen.getByTestId('glucose-input')).toHaveProp('value', '');
  });

  it('the estimate never becomes the carbs value', async () => {
    await start({ capture: async () => PHOTO, estimate: async () => estimateOf() });
    await waitFor(() => expect(screen.getByTestId('review-screen')).toBeOnTheScreen());
    for (const index of [0, 1]) {
      await fireEvent.press(screen.getByTestId(`review-item-${index}-ack`));
    }
    await fireEvent.press(screen.getByTestId('review-continue'));

    await waitFor(() => expect(screen.getByTestId('glucose-input')).toBeOnTheScreen());
    await fireEvent.changeText(screen.getByTestId('glucose-input'), '120');
    await fireEvent.press(screen.getByTestId('submit-glucose'));
    await waitFor(() => expect(screen.getByTestId('confirm-glucose')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('confirm-glucose'));
    await waitFor(() => expect(screen.getByTestId('age-0')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('age-0'));

    // The whole point: the carbs field is empty even though a 90 g central estimate exists.
    await waitFor(() => expect(screen.getByTestId('carbs-input')).toBeOnTheScreen());
    expect(screen.getByTestId('carbs-input')).toHaveProp('value', '');
  });

  it('discarding the photo returns home', async () => {
    await start({ capture: async () => PHOTO, estimate: async () => estimateOf() });
    await waitFor(() => expect(screen.getByTestId('review-screen')).toBeOnTheScreen());
    await fireEvent.press(screen.getByTestId('review-discard'));
    await waitFor(() => expect(screen.getByTestId('home-screen')).toBeOnTheScreen());
  });
});

// -----------------------------------------------------------------------------------------------
// The client's own validation, driven directly
// -----------------------------------------------------------------------------------------------

describe('estimate response validation', () => {
  it('accepts a body that satisfies the contract', () => {
    expect(parseEstimateResponse(wireEstimate()).kind).toBe('ESTIMATE');
  });

  it.each([
    ['null', null],
    ['a string', 'two rounds of khobz'],
    ['a number', 90],
    ['an array', []],
    ['no kind', { items: [] }],
    ['an unknown kind', { kind: 'PROBABLY_FINE' }],
  ])('rejects %s', (_name, body) => {
    expect(parseEstimateResponse(body).kind).toBe('UNAVAILABLE');
  });

  it.each([
    ['no items', { items: [] }],
    ['a total above the engine ceiling', { total: { low_g: 500, central_g: 600, high_g: 700 } }],
    ['high below low', { total: { low_g: 100, central_g: 90, high_g: 80 } }],
    ['a negative low', { total: { low_g: -1, central_g: 90, high_g: 119 } }],
    ['confidence above 1', { confidence: 2 }],
    ['a missing model version', { model_version: '' }],
  ])('rejects an estimate with %s', (_name, over) => {
    expect(parseEstimateResponse(wireEstimate(over)).kind).toBe('UNAVAILABLE');
  });

  it.each([
    ['an unknown basis', { basis: 'vibes' }],
    ['an empty label', { label: '' }],
    ['item carbs over the ceiling', { carbs: { low_g: 0, central_g: 10, high_g: 900 } }],
    ['item confidence out of range', { confidence: 5 }],
  ])('rejects an item with %s', (_name, itemOver) => {
    const base = wireEstimate();
    const items = [{ ...base.items[0], ...itemOver }, base.items[1]];
    expect(parseEstimateResponse({ ...base, items }).kind).toBe('UNAVAILABLE');
  });

  it('maps a server refusal to its reason rather than to MALFORMED', () => {
    const result = parseEstimateResponse({
      kind: 'UNRECOGNIZED',
      reason: 'TOO_DARK',
      model_version: 'v0',
    });
    expect(result).toStrictEqual({ kind: 'UNAVAILABLE', reason: 'TOO_DARK' });
  });
});

describe('estimate transport', () => {
  const photoUri = 'file:///tmp/x.jpg';

  it('treats an unconfigured base url as unavailable without a request', async () => {
    let called = false;
    const result = await requestEstimate({
      photoUri,
      icr: 10,
      baseUrl: '',
      fetchImpl: (async () => {
        called = true;
        return new Response('{}');
      }) as unknown as typeof fetch,
    });
    expect(result).toStrictEqual({ kind: 'UNAVAILABLE', reason: 'NOT_CONFIGURED' });
    expect(called).toBe(false);
  });

  it.each([503, 415, 413, 500])('treats HTTP %s as unavailable', async (statusCode) => {
    const result = await requestEstimate({
      photoUri,
      icr: 10,
      baseUrl: 'http://localhost:8000',
      fetchImpl: (async () =>
        new Response('{}', { status: statusCode })) as unknown as typeof fetch,
    });
    expect(result).toStrictEqual({ kind: 'UNAVAILABLE', reason: `HTTP_${statusCode}` });
  });

  it('treats a thrown fetch - offline, abort, DNS - as unavailable', async () => {
    const result = await requestEstimate({
      photoUri,
      icr: 10,
      baseUrl: 'http://localhost:8000',
      fetchImpl: (async () => {
        throw new Error('Network request failed');
      }) as unknown as typeof fetch,
    });
    expect(result).toStrictEqual({ kind: 'UNAVAILABLE', reason: 'UNREACHABLE' });
  });

  it('treats a non-JSON body as unavailable', async () => {
    const result = await requestEstimate({
      photoUri,
      icr: 10,
      baseUrl: 'http://localhost:8000',
      fetchImpl: (async () => new Response('<html>captive portal</html>')) as unknown as typeof fetch,
    });
    expect(result.kind).toBe('UNAVAILABLE');
  });

  it('parses a good response', async () => {
    const result = await requestEstimate({
      photoUri,
      icr: 10,
      baseUrl: 'http://localhost:8000',
      fetchImpl: (async () =>
        new Response(JSON.stringify(wireEstimate()), {
          headers: { 'content-type': 'application/json' },
        })) as unknown as typeof fetch,
    });
    expect(result.kind).toBe('ESTIMATE');
  });
});
