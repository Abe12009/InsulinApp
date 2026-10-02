# apps/mobile — Expo prototype

> **PROTOTYPE — NOT FOR REAL DOSING.** Every result screen carries that banner, and it means it.
> Synthetic data only. See the [repository README](../../README.md).

The first thing a person actually touches. No camera, no CV, no BLE, no backend calls, no
accounts — everything stays on the device.

## The one rule

**This app contains no dose arithmetic.** Not a formula, not a threshold, not a rounding step.
`src/engine.ts` maps stored rows into a `DoseInput`, calls `calculateDose`, and hands the result
back unchanged. Every number comes from `@insuliscan/dosing-engine`, which is covered to 100%
branches and traced to tests in [docs/traceability.md](../../docs/traceability.md).

If a dose looks wrong, there is exactly one place to look — and it is not here.

## The flow

```
Setup → Glucose → echo → "how long ago?" → Carbs → Confirm carbs → Result
                                                                     ├─ RECOMMENDATION            → Injection
                                                                     ├─ REQUIRES_HARD_CONFIRMATION → HardConfirm → Injection
                                                                     ├─ LOCKOUT                   → (new reading only)
                                                                     └─ REFUSED                   → (new reading only)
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
- **Type-it-back echo.** Glucose and carbs are both echoed in 64 pt type for confirmation before
  they are used or stored. This is the real guard against a decimal slip; the engine's 400 g carb
  ceiling only catches the large ones.
- **Nothing is ever prefilled.** Glucose and carbs start empty on every pass, including after a
  lockout, a refusal, or a completed dose. A rejected echo clears the value rather than keeping it.
- **Carbs are confirmed explicitly.** `carbsUserConfirmed` can only become true through the
  Confirm-carbs screen, and the engine refuses without it.

## Time

`src/clock.ts` captures `Date.now()` and `performance.now()` once, then derives every timestamp as
`bootWall + (performance.now() − bootMonotonic)`. So `now` and `glucoseTimestamp` are differences
of **one** clock — obligation 1 of the engine README's device-clock section.

Changing the system time moves `Date.now()` but not `performance.now()`, so the drift is
detectable. Past a 2-minute threshold the app **refuses to calculate**, discards the reading and
asks the user to test again (obligation 4). Skew that existed *before* launch cannot be detected
by anything on the device, which is why the reading's age is always on screen.

Age is collected as "how long ago?" rather than a time picker: it is the quantity the 15-minute
staleness rule actually uses, and it asks the user nothing they have to compute.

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
tap does. The dose field is pre-filled with the suggestion but editable, and whatever is entered
is what gets stored — a difference from the suggestion is flagged, not corrected.

Parameter edits **always insert a new version**. There is no update path, and an `UPDATE` would be
refused by the trigger anyway.

## Running

```bash
npm run typecheck     # tsc --noEmit
npm run lint          # eslint
npm test              # jest + React Native Testing Library, 65 tests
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
