# apps/mobile — Expo prototype

> **PROTOTYPE — NOT FOR REAL DOSING.** Every result screen carries that banner, and it means it.
> Synthetic data only. See the [repository README](../../README.md).

The first thing a person actually touches. No BLE, no accounts. Everything stays on the device
**except** a meal photograph, if the photo flow is enabled: that goes to `apps/api` for a
carbohydrate estimate and is never stored. See "The photo flow" below.

## The one rule

**No dose this app shows is calculated by this app.** `src/engine.ts` maps stored rows into a
`DoseInput`, calls `calculateDose`, and hands the result back unchanged. Every dose number comes from
`@insuliscan/dosing-engine`, which is covered to 100% branches and traced to tests in
[docs/traceability.md](../../docs/traceability.md).

If a dose looks wrong, there is exactly one place to look — and it is not here.

### The one bounded exception, added with the photo flow

`src/illustrative.ts` divides a carbohydrate range by the user's carb ratio, to show what an
estimate's *uncertainty* costs in insulin ("about 7.5 to 14.5 U at your ratio"). That is the only
arithmetic in this app that touches units, and cv-plan §2 rule 4 asks for it because a 70 g band is
abstract while a 7 U band is a judgement a person can actually make.

Four things keep it from being a dose, and all four are tested:

1. **It is not rounded to a pen increment**, so the figure visibly is not dialable. This is the
   important one.
2. No correction, no IOB, no cap, no gate — it is one division.
3. Its output feeds nothing: no state, no storage, no engine input.
4. It is labelled as an illustration at every call site, and the screen says "It is not a dose".

If a change wants to round it, add to it, or store it, that change has turned it into a second dose
calculator. Don't.

## The flow

```
Setup → Glucose → echo → "how long ago?" ─┬─ ≤15 min → Carbs → Confirm carbs ─┬─ ≤150 g ──────────────┐
                                          │                                   └─ >150 g → LargeMeal ─┤
                                          └─ older   → "too old" dead end                            │
                                                                                                     v
                                                                                                  Result
                                                       ├─ RECOMMENDATION             → Injection
                                                       ├─ REQUIRES_HARD_CONFIRMATION → HardConfirm → Injection
                                                       ├─ LOCKOUT                    → (new reading)
                                                       └─ REFUSED                    → (new reading)

Glucose entry also offers: Correct last injection · Log an earlier injection
Result / HardConfirm / LOCKOUT all offer: Back to carbs
```

One typed reducer (`src/flow/state.ts`) rather than a navigation library: the flow is strictly
linear with no history and no deep links. Swap in expo-router when there are tabs or a log screen.

### Result handles all four variants

`DoseResult` is a discriminated union, so the switch in `ResultScreen` is exhaustive **by type** —
adding a variant to the engine makes this app fail to compile rather than render a blank screen.
`LOCKOUT` and `REFUSED` carry no `doseUnits` field at all, so showing a dose for them is
unrepresentable, not merely avoided.

Every refusal is shown in plain language **with the fix**, mapped in `src/copy.ts` as
`Record<ReasonCode, …>`. A new engine reason code will not compile until it has wording.

## Input-error guards

- **mg/dL only**, with the unit rendered beside the field at all times — never a bare number box.
- **Type-it-back echo.** Glucose, carbs and the injected dose are all echoed in large type for
  confirmation before they are used or stored. This is the real guard against a decimal slip; the
  engine's 400 g carb ceiling only catches the large ones.
- **A reading the engine would reject never reaches it.** The age question offers only ages the
  engine accepts, plus "More than 15 min ago", which is a dead end: nothing is stored, nothing is
  calculated, and there is no REFUSED result, because a refusal there would be the app telling the
  user something it already knew. There is also no honest `measured_at` to write, since "more than
  15 minutes" is not a time.
- **A very large meal needs a second confirmation.** Above `LARGE_MEAL_CARBS_G` (150 g, in
  `src/thresholds.ts`, flagged for clinician review) an extra screen re-states the figure in large
  type. The reducer decides on the grams, so no screen can route around it.
- **The injected dose must be dialable.** A value that is not a multiple of the profile's pen
  increment is rejected with "your pen doses in 0.5 U steps — enter 6.5 or 7.0, not 6.3". This is
  validation against the user's own pen, not dose arithmetic; the engine still owns all rounding.
- **Nothing is ever prefilled.** Glucose and carbs start empty on every pass, including after a
  lockout, a refusal, or a completed dose. A rejected echo clears the value rather than keeping it.
- **Carbs are confirmed explicitly.** `carbsUserConfirmed` can only become true through the
  Confirm-carbs screen, and the engine refuses without it.

## Time

**Every instant is stamped with BOTH clocks, and elapsed time is the LARGER of the two.**

```
elapsed = max(nowWall - stampWall, nowMonotonic - stampMonotonic)
```

Each clock fails differently — the wall clock jumps, the monotonic clock can be suspended while the
device sleeps — and the larger value is always the safer one: a reading can only look more stale and
insulin less active, never the reverse.

| Scenario | wall | monotonic | used | result |
|---|---|---|---|---|
| monotonic suspended in background | 30 min | ~0 | wall | refused as stale |
| wall moved backwards | −2 h | 30 min | monotonic | refused as stale |
| wall moved forwards | +5 h | 2 min | wall | refused, though it was fresh |

The last row is a **false refusal** and it is deliberate. Both stored rows and the live flow carry
the pair, so `glucose_entries` and `injections` have `*_monotonic_ms` and `boot_id` columns.

`performance.now()` restarts at zero in a new process, so a stored monotonic value is only
comparable within the session that wrote it — hence `boot_id`. **Across a restart only the wall
clock is available**, so a wall clock moved backwards while the app was closed is undetectable.
Skew that existed before launch is invisible to both. That is why the reading's age is always on
screen.

Separately, a wall/monotonic divergence over 2 minutes trips a skew detector that **refuses to
calculate** and discards the reading (obligation 4). The two mechanisms are independent and both
fire in a real clock jump.

Age is collected as "how long ago?" rather than a time picker: it is the quantity the 15-minute
staleness rule actually uses, and it asks the user nothing they have to compute.

The staleness limit itself is **imported from the engine** (`MAX_READING_AGE_MINUTES`) rather than
re-declared, so the app cannot drift from the rule it is anticipating. `readingIsStale()` in
`src/clock.ts` is the single predicate.

**Drafts expire.** A flow left open while the phone is in a pocket must not come back usable. An
`AppState` subscription checks on return to `active`: if the reading would now be stale, the draft
is discarded back to glucose entry with a notice. A *killed* app needs no code — the flow lives in
the reducer and nothing persists it.

**Back navigation keeps the reading and clears the carbs.** Back from result, hard-confirm or
lockout drops the verdict and the carbs but keeps the glucose reading, because re-measuring costs a
test strip and a finger prick. That is convenience, not a bypass: the recompute goes through the
engine with the original timestamp, so a reading that went stale while the user deliberated comes
back REFUSED. Going back from a lockout and changing the carbs simply locks out again.

## Storage

`expo-sqlite`, offline-first, mirroring the API's conventions (ADR 0004/0005): client-generated
UUIDs, device timestamp and `recorded_at` kept separately, and **append-only** — corrections are
new rows with `correction_of_id` set, enforced by SQLite triggers rather than by convention.

Two write points, and only two:

| When | What |
|---|---|
| A result is **shown** | one `dose_calculations` row — including for `LOCKOUT` and `REFUSED`, because what the app told the user is part of the record |
| The user taps **"I injected this dose"** | one `injections` row, with the dose actually entered |

**An injection is never inferred.** Navigating to the injection screen writes nothing; only the
tap does.

**The dose field starts empty.** The suggestion appears beside it as text, never as a value in the
box: prefilling anchors the user to the recommended number on the one screen whose entire purpose
is to record what they actually did. When the entered dose differs, both numbers are shown side by
side and the difference is flagged, not corrected.

**Corrections are rows, not edits.** The glucose screen lists **every** injection still inside the
insulin-action window — not just the latest — each with its own *Correct it*, plus *Log an earlier
injection*. A correction INSERTs a row pointing at the original via `correction_of_id`, carrying the
original's insulin type and its link to the calculation; the original stays exactly as recorded,
because it is what the user believed at the time. The local append-only trigger would refuse an
UPDATE anyway.

**A reading is spent once a dose is injected on it.** Logging an injection clears the reading from
the flow, so neither Back nor a new calculation can reuse it, and a fresh reading is required.
Durably, consumption is **derived** from `injections ⋈ dose_calculations.glucose_entry_id` rather
than stored in a second column that could disagree with it.

**What the engine sees as insulin-on-board is the logged dose, not the suggested one** — corrected
values included, superseded rows excluded, retrospective entries counted at their backdated time.
That is the whole of `tests/injectionLog.test.tsx`.

Parameter edits **always insert a new version**. There is no update path, and an `UPDATE` would be
refused by the trigger anyway.

### The photo flow

`Scan meal` → camera → on-device EXIF strip → `POST /v1/estimate-carbs` → review → **the existing
carbs keypad**. Every arrow after the estimate is advisory; the carbohydrate figure that reaches the
engine is still one the user typed, under `SR-3`.

```
Scan meal ─ permission denied ─→ PhotoDeniedScreen ─→ manual entry
          ─ cancelled ─────────→ home
          ─ photo ─→ estimate ─┬─ ESTIMATE ────────→ ReviewScreen ─→ carbs keypad (EMPTY)
                               └─ anything else ───→ carbs keypad (EMPTY)
```

"Anything else" is every non-estimate outcome, deliberately collapsed into one destination:
LOW_CONFIDENCE, UNRECOGNIZED, a timeout, an offline phone, a 413/415/503, a body that fails the
contract. There is no error dialog and no retry loop, because the user's next step is the same for all
of them and it is the step that always worked.

**The review screen is friction on purpose** (cv-plan §2): ranges are the headline and the central
value is demoted, every item needs its own tap with no accept-all, the uncertainty is shown in units,
the blind spots a photo has are named as prompts, and the screen produces **no number** — it hands off
to the keypad with an empty field. `tests/review.test.tsx` pins each of those so a later
"simplification" fails there rather than shipping.

**Privacy.** EXIF and GPS are stripped twice: here by re-encoding through `expo-image-manipulator`
before upload, and again on the server. A failed strip is treated as `UNAVAILABLE` and the photo is
**not** sent — that is the one outcome `src/photo.ts` exists to prevent. The photo is never stored, by
the app or the server.

**Configuration.** `apiBaseUrl` in `app.json`'s `extra` block. Empty means no backend, which is the
normal state of this prototype and is not an error: the client returns `NOT_CONFIGURED` and the app
uses manual entry.

**Unverified by any test here:** the real camera, the real permission dialogs, that
`expo-image-manipulator` actually drops EXIF from a real photo, and any real model call. Both native
modules are mocked under Jest. See the session notes.

## Storage parity: the component under test is not the component that ships

Tests run against **`node:sqlite`**; the app ships **`expo-sqlite`**. That driver sits in the path of
the insulin-on-board calculation, so the gap matters
(see [risk-matrix.md](../../docs/regulatory/risk-matrix.md) H-13 and
[software-lifecycle.md](../../docs/regulatory/software-lifecycle.md) §4d).

`tests/parityScenario.ts` holds the write -> correction -> IOB-read path as a **framework-free**
function returning facts rather than calling `expect`, precisely so it can be pointed at either
driver. `tests/storageParity.test.ts` runs it against `node:sqlite` in CI.

**It cannot run against `expo-sqlite` in CI.** Three findings, each established by trying it rather
than assumed:

1. Under `jest-expo`, `expo-sqlite`'s JS layer imports fine - all 15 exports resolve - and then
   `openDatabaseAsync` throws `TypeError: _ExpoSQLite.default.NativeDatabase is not a constructor`.
   jest-expo stubs the native module, so no SQL can execute.
2. **The package ships a Node build that is a deliberate no-op**, and this is the trap worth knowing
   about. `expo-sqlite/web/SQLiteModule.node.ts` opens with *"expo-sqlite is not supported on server
   runtime, this file contains a dummy implementation for the server runtime"*; its `execAsync` is an
   empty function. Routing the scenario through it would produce a **green run against a database
   that executed nothing**. Do not reach for it.
3. The real web path needs `window`, a Worker and wa-sqlite wasm - and is a different SQLite build
   from the one on iOS/Android anyway, so it would be partial parity at best.

Closing this properly needs a device or emulator runner (Detox or Maestro plus an EAS build). Until
then it is a **manual pre-release gate**, not automation.

#### Running it manually on a device

```ts
// App.tsx - TEMPORARY, remove before committing
import { openExpoDriver } from './src/db/expo';
import { runParityScenario, summariseParity } from './tests/parityScenario';

useEffect(() => {
  void (async () => {
    // Use a throwaway database name: the scenario migrates and writes.
    console.log(summariseParity(await runParityScenario(await openExpoDriver('parity-check.db'))));
  })();
}, []);
```

```bash
npx expo start            # then open on a physical device or emulator
```

Read the console. A pass prints `storage parity: N/N checks passed - OK`; a failure names each
check with its expected and actual value, which is why the scenario returns facts instead of
throwing on the first problem. Delete the database afterwards (`expo-sqlite`'s
`deleteDatabaseAsync`) or the next run starts non-empty and the first check fails.

**Expected outcome is unknown** - nobody has run this against `expo-sqlite` yet. A failure would be
a genuine finding, not a broken test.

## Running

```bash
npm run typecheck     # tsc --noEmit
npm run lint          # eslint
npm test              # jest + React Native Testing Library, 138 tests
npm start             # expo (not exercised in CI; see below)
```

The storage and clock tests run against a **real SQLite** via `node:sqlite`, executing the app's
own DDL and triggers — not a mock. `src/db/driver.ts` is the seam: `expo.ts` for the app,
`node.ts` for tests.

**Not verified:** the app has never been launched on a device or simulator in this repository. The
suite passing is not the same as having seen it run.

## Gotchas

- **RNTL 14's `toHaveTextContent` matches exactly**, not as a substring. Pass `{ exact: false }`.
- **RNTL 14's `render` is async.** `await render(...)`.
- **Expo SDK 57 pins react-native 0.86.3.** Transitive peers declared as `"*"` will pull a newer
  RN and leave two copies in one Jest run; the root `package.json` has an `overrides` entry to
  prevent that.
- **SQLite row triggers do not fire on zero-row statements.** An `UPDATE` matching nothing
  succeeds silently — there is nothing to protect, but it surprises a test that forgets to seed.
- **Adding a screen means handling it in the reducer's `Step` union**, which is exhaustive.
- **Do not write a ref during render** (`react-hooks/refs`). The AppState subscription reads the
  reading timestamp from its effect closure and re-subscribes when it changes, which is cheaper
  than it sounds: it changes once per flow.
- **`PRAGMA foreign_keys = ON` is on**, so a test that invents a `dose_calculation_id` fails with
  "FOREIGN KEY constraint failed" rather than quietly storing a dangling link.
- **`clock.now()` is the WALL clock**, not a projection. The monotonic reading travels separately in
  a `Stamp`; use `elapsedMsSince` rather than subtracting timestamps by hand.
- **`expo-sqlite` cannot run under Jest**, and the Node build inside the package is an explicit
  dummy whose `execAsync` does nothing - a test routed through it passes while executing no SQL.
  See "Storage parity" above.
- **Hermes has no `crypto`, no `Buffer`, no `process`.** Node has all three, so code using them bare
  type-checks and passes every test, then crashes on a phone. This happened: `src/ids.ts` called
  `crypto.getRandomValues` and crashed on "Save settings" with `ReferenceError: Property 'crypto'
  doesn't exist`. `no-restricted-globals` in `eslint.config.js` now bans them bare; `globalThis.crypto`
  with a fallback is still allowed, and `tests/hermes.test.ts` runs the flow with those globals deleted.
- **A test must not `delete globalThis.expo`.** jest-expo lazily mocks `expo-modules-core` with a
  factory that destructures `globalThis.expo`; removing the object makes the whole suite fail to load
  with `Cannot read properties of undefined (reading 'EventEmitter')`. Replace individual keys instead.
- **Do not run `npx expo install --check --fix` or apply expo-doctor's version advice casually.** Its
  expected set pins `react@19.2.3` while the root resolves `19.3.0`, which installs a SECOND React
  under `apps/mobile/node_modules/` and breaks every render test with
  `Cannot read properties of null (reading 'useReducer')`. Aligning to the SDK set is a real upgrade
  pass, not a flag.
- **New columns are applied by probing `PRAGMA table_info`**, not a version ladder: the original
  schema never set `user_version`, so a pre-existing database is indistinguishable from a fresh one
  by version alone. See `ADDED_COLUMNS` in `src/db/schema.ts`.
