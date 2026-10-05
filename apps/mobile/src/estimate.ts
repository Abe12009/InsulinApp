/**
 * The client for the carbohydrate-estimate endpoint, and the rule that nothing here can fail loudly.
 *
 * Mirrors `docs/cv-plan.md` section 2 and the server's pydantic contract in
 * `apps/api/insuliscan_api/vision/contract.py`. The two are written from the same specification and
 * will drift if nobody is careful; the mobile tests use the same fixture shapes as the API tests
 * precisely so a drift shows up as a test failure on one side.
 *
 * ## Every failure is manual entry
 *
 * Timeout, offline, 503, 415, malformed JSON, a body that does not satisfy the contract: all of them
 * return `{ kind: 'UNAVAILABLE' }` and the app sends the user to the carbs keypad. There is no error
 * dialog and no retry loop, because the manual path is not a fallback bolted on for failures - it is
 * the path that worked before any of this existed, and the only one that ever produced a dose.
 *
 * ## Validation happens again, here
 *
 * The server already validates strictly. This validates again, because the app must not trust a
 * response just because it came from our own host: a misconfigured base URL, a captive portal login
 * page, or a stale server build would all return something. Belt and braces at a boundary that ends
 * in an insulin dose is proportionate.
 */

import { API_BASE_URL } from './config';

export interface CarbRange {
  lowG: number;
  centralG: number;
  highG: number;
}

export interface EstimateItem {
  label: string;
  quantity: string;
  carbs: CarbRange;
  confidence: number;
  basis: 'user_count' | 'user_household_measure' | 'reference_object' | 'model_estimate';
}

export type EstimateResult =
  | { kind: 'ESTIMATE'; items: EstimateItem[]; total: CarbRange; confidence: number; modelVersion: string }
  /** Recognised but not trusted, or not recognised, or unreachable. All lead to manual entry. */
  | { kind: 'UNAVAILABLE'; reason: string };

/** Matches the engine's carb ceiling, so an estimate can never propose something it would refuse. */
const MAX_CARBS_G = 400;

/** The user is standing in front of a meal. A later answer is not a better one. */
const REQUEST_TIMEOUT_MS = 15_000;

const unavailable = (reason: string): EstimateResult => ({ kind: 'UNAVAILABLE', reason });

/** The wire shape: snake_case, matching the server's pydantic models. */
interface WireRange {
  low_g: number;
  central_g: number;
  high_g: number;
}

const isRange = (value: unknown): value is WireRange => {
  if (typeof value !== 'object' || value === null) return false;
  const r = value as Record<string, unknown>;
  const low = r.low_g;
  const central = r.central_g;
  const high = r.high_g;
  if (typeof low !== 'number' || !Number.isFinite(low)) return false;
  if (typeof central !== 'number' || !Number.isFinite(central)) return false;
  if (typeof high !== 'number' || !Number.isFinite(high)) return false;
  return low >= 0 && low <= central && central <= high && high <= MAX_CARBS_G;
};

const toRange = (value: WireRange): CarbRange => ({
  lowG: value.low_g,
  centralG: value.central_g,
  highG: value.high_g,
});

const BASES = ['user_count', 'user_household_measure', 'reference_object', 'model_estimate'];

const isItem = (value: unknown): boolean => {
  if (typeof value !== 'object' || value === null) return false;
  const i = value as Record<string, unknown>;
  return (
    typeof i.label === 'string' &&
    i.label.length > 0 &&
    typeof i.quantity === 'string' &&
    i.quantity.length > 0 &&
    typeof i.confidence === 'number' &&
    i.confidence >= 0 &&
    i.confidence <= 1 &&
    typeof i.basis === 'string' &&
    BASES.includes(i.basis) &&
    isRange(i.carbs)
  );
};

/**
 * Turn an arbitrary parsed body into a result. Exported for the tests, which drive every malformed
 * shape through exactly this function rather than through a mock of it.
 */
export const parseEstimateResponse = (body: unknown): EstimateResult => {
  if (typeof body !== 'object' || body === null) return unavailable('MALFORMED');
  const b = body as Record<string, unknown>;

  if (b.kind === 'LOW_CONFIDENCE' || b.kind === 'UNRECOGNIZED') {
    // A refusal the server stands behind. Same destination as any other non-estimate.
    return unavailable(typeof b.reason === 'string' ? b.reason : 'UNRECOGNIZED');
  }
  if (b.kind !== 'ESTIMATE') return unavailable('MALFORMED');

  if (!Array.isArray(b.items) || b.items.length === 0) return unavailable('MALFORMED');
  if (!b.items.every(isItem)) return unavailable('MALFORMED');
  if (!isRange(b.total)) return unavailable('MALFORMED');
  if (typeof b.confidence !== 'number' || b.confidence < 0 || b.confidence > 1) {
    return unavailable('MALFORMED');
  }
  if (typeof b.model_version !== 'string' || b.model_version.length === 0) {
    return unavailable('MALFORMED');
  }

  return {
    kind: 'ESTIMATE',
    items: (b.items as Record<string, unknown>[]).map((i) => ({
      label: i.label as string,
      quantity: i.quantity as string,
      carbs: toRange(i.carbs as WireRange),
      confidence: i.confidence as number,
      basis: i.basis as EstimateItem['basis'],
    })),
    total: toRange(b.total),
    confidence: b.confidence,
    modelVersion: b.model_version,
  };
};

export interface EstimateRequest {
  /** A local file URI for the already-stripped JPEG. The bytes never touch this module. */
  photoUri: string;
  icr: number;
  /** Injected in tests. */
  fetchImpl?: typeof fetch;
  baseUrl?: string;
}

export const requestEstimate = async ({
  photoUri,
  icr,
  fetchImpl = fetch,
  baseUrl = API_BASE_URL,
}: EstimateRequest): Promise<EstimateResult> => {
  if (baseUrl.length === 0) {
    // No backend configured: the normal state of this prototype, and not an error.
    return unavailable('NOT_CONFIGURED');
  }

  const form = new FormData();
  // React Native's FormData takes this shape for a file; the cast is unavoidable because the DOM
  // typings describe a Blob here and RN accepts a URI descriptor instead.
  form.append('photo', { uri: photoUri, name: 'meal.jpg', type: 'image/jpeg' } as unknown as Blob);
  form.append('icr', String(icr));

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const response = await fetchImpl(`${baseUrl}/v1/estimate-carbs`, {
      method: 'POST',
      body: form,
      signal: controller.signal,
    });

    if (!response.ok) {
      // 413, 415, 503 and anything else: the server already decided this is not an estimate.
      return unavailable(`HTTP_${response.status}`);
    }

    return parseEstimateResponse(await response.json());
  } catch {
    // Abort, offline, DNS failure, a body that is not JSON. Deliberately one branch: the user's
    // next step is identical for all of them.
    return unavailable('UNREACHABLE');
  } finally {
    clearTimeout(timer);
  }
};
