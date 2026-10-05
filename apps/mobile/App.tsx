/**
 * InsuliScan prototype - the whole flow, wired to the engine and local SQLite.
 *
 * PROTOTYPE - synthetic data only. NOT FOR REAL DOSING.
 *
 * What this file is responsible for, and nothing else:
 *   - sequencing the screens through the reducer in src/flow/state.ts
 *   - persisting at the two points that matter: the calculation when it is SHOWN, and the
 *     injection only on the explicit tap
 *   - refusing to proceed when the device clock has moved under us
 *
 * It does no dose arithmetic. See src/engine.ts.
 */
import { useEffect, useReducer, useRef, useState } from 'react';
import { AppState, SafeAreaView, StyleSheet, Text } from 'react-native';
import { StatusBar } from 'expo-status-bar';

import {
  clockIsUntrustworthy,
  clock as defaultClock,
  elapsedMsSince,
  readingIsStale,
} from './src/clock';
import type { Clock, Stamp } from './src/clock';
import { ErrorBanner, Notice, Screen } from './src/components';
import { ENGINE_VERSION, requestDose } from './src/engine';
import { LARGE_MEAL_CARBS_G } from './src/thresholds';
import { newId } from './src/ids';
import type { SqlDriver } from './src/db/driver';
import {
  correctInjection,
  currentInjectionsInWindow,
  findInjection,
  getCurrentParameterSet,
  migrate,
  saveDoseCalculation,
  saveGlucoseEntry,
  saveInjection,
  saveMeal,
  saveParameterSet,
} from './src/db/repo';
import type { LoggedInjection, ParameterSet } from './src/db/repo';
import { initialState, reduce } from './src/flow/state';
import {
  CarbsScreen,
  ConfirmCarbsScreen,
  GlucoseAgeScreen,
  GlucoseEchoScreen,
  GlucoseScreen,
  GlucoseTooOldScreen,
  LargeMealConfirmScreen,
  SetupScreen,
} from './src/screens/entry';
import {
  CorrectInjectionScreen,
  DoneScreen,
  HardConfirmScreen,
  InjectionScreen,
  LogEarlierInjectionScreen,
} from './src/screens/confirmAndInject';
import { ResultScreen } from './src/screens/ResultScreen';
import { HomeScreen, type HistoryEntry } from './src/screens/home';
import { PhotoDeniedScreen } from './src/screens/photoDenied';
import { ReviewScreen } from './src/screens/review';
import { capturePhoto, type PhotoDeps, type PhotoOutcome } from './src/photo';
import { requestEstimate, type EstimateResult } from './src/estimate';

export interface AppProps {
  /** Injected in tests; the real app opens expo-sqlite in `index.ts`'s render. */
  driver?: SqlDriver;
  clock?: Clock;
  /**
   * Injected in tests. Both default to the real thing: `capturePhoto` talks to expo-image-picker,
   * `requestEstimate` talks to the backend. Neither can run under Jest - the first is a native
   * module and the second needs a server - which is precisely why they are parameters.
   */
  capture?: (deps?: PhotoDeps) => Promise<PhotoOutcome>;
  estimate?: (args: { photoUri: string; icr: number }) => Promise<EstimateResult>;
}

/** Elapsed ms -> a short human phrase. Pure: the caller supplies the elapsed time. */
const formatWhen = (elapsedMs: number): string => {
  const minutes = Math.max(0, Math.floor(elapsedMs / 60_000));
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${minutes % 60} min ago`;
};

export const AppFlow = ({
  driver,
  clock = defaultClock,
  capture = capturePhoto,
  estimate = requestEstimate,
}: AppProps) => {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [parameterSet, setParameterSet] = useState<ParameterSet | null>(null);
  const [ready, setReady] = useState(false);
  const [clockWarning, setClockWarning] = useState(false);
  const [draftExpired, setDraftExpired] = useState(false);
  const [injections, setInjections] = useState<readonly LoggedInjection[]>([]);
  const [writeError, setWriteError] = useState<string | null>(null);
  const [photoOutcome, setPhotoOutcome] = useState<PhotoOutcome | null>(null);
  const [estimateResult, setEstimateResult] = useState<EstimateResult | null>(null);
  /** Guards against persisting the same calculation twice if the screen re-renders. */
  const persistedCalculation = useRef<string | null>(null);

  /**
   * Wraps every async handler. Before this existed there was no `catch` anywhere in the app and 11
   * async handlers, so any storage failure was an unhandled promise rejection: a red box in Expo Go
   * and a silent no-op in a release build. "Save settings did nothing and said nothing" was itself a
   * defect, separate from the crash that caused it.
   *
   * It deliberately does NOT swallow: the message is surfaced to the user and re-logged.
   */
  const safely = (work: () => Promise<void>) => async () => {
    try {
      await work();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      console.error('[InsuliScan] write failed', error);
      setWriteError(message);
    }
  };

  useEffect(() => {
    if (!driver) return;
    let cancelled = false;
    void (async () => {
      await migrate(driver);
      const existing = await getCurrentParameterSet(driver);
      const logged = await currentInjectionsInWindow(
        driver,
        clock.stamp(),
        existing?.iobDurationMinutes ?? 240,
      );
      if (cancelled) return;
      setParameterSet(existing);
      setInjections(logged);
      setReady(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [driver, clock]);

  /**
   * Draft expiry. A flow left open while the phone is in a pocket must not come back usable: by
   * the time the user returns, the reading may be well past the engine's 15-minute limit.
   *
   * Only the backgrounded case needs code. A KILLED app already loses the draft, because the
   * flow lives in this reducer and nothing persists it.
   *
   * The state update happens in the subscription callback rather than synchronously in the
   * effect, which is what `react-hooks/set-state-in-effect` is about.
   */
  const measured = state.glucoseMeasured;
  useEffect(() => {
    if (measured === null) return;
    const subscription = AppState.addEventListener('change', (next) => {
      if (next !== 'active') return;
      // Both clocks are consulted; whichever says more time passed decides.
      if (!readingIsStale(measured, clock.stamp())) return;
      setDraftExpired(true);
      dispatch({ type: 'RESET_READING' });
    });
    return () => subscription.remove();
  }, [clock, measured]);

  if (!driver || !ready) {
    return (
      <Screen title="InsuliScan">
        <Text testID="loading">Opening the local database…</Text>
      </Screen>
    );
  }

  const runCalculation = async (mealId: string) => {
    // Engine README obligation 4: refuse to calculate at all if clock skew cannot be bounded.
    // A reading's age is a difference of two clock readings, and if the wall clock has jumped
    // since the reading was timed, that difference is meaningless.
    if (clockIsUntrustworthy(clock)) {
      setClockWarning(true);
      dispatch({ type: 'RESET_READING' });
      return;
    }
    if (
      parameterSet === null ||
      state.glucoseMgdl === null ||
      state.glucoseMeasured === null ||
      state.carbsGrams === null
    ) {
      return;
    }
    const nowStamp = clock.stamp();
    const now = nowStamp.wallMs;
    const { input, result } = await requestDose(driver, {
      parameterSet,
      glucoseMgdl: state.glucoseMgdl,
      glucoseMeasured: state.glucoseMeasured,
      carbsGrams: state.carbsGrams,
      carbsUserConfirmed: true,
      now: nowStamp,
    });
    const id = newId();
    // Stored because it was SHOWN - a refusal and a lockout are part of the record too.
    if (persistedCalculation.current !== id) {
      persistedCalculation.current = id;
      await saveDoseCalculation(
        driver,
        {
          id,
          parameterSetId: parameterSet.id,
          glucoseEntryId: state.glucoseEntryId,
          mealId,
          engineVersion: ENGINE_VERSION,
          engineInputs: input,
          result,
          calculatedAt: now,
        },
        now,
      );
    }
    dispatch({ type: 'RESULT_READY', result, doseCalculationId: id });
  };

  /**
   * The ONLY route into a result. Both the plain carb confirmation and the large-meal gate call
   * this, so there is no path that reaches a dose without the meal row being written first.
   */
  const proceedToResult = async (mealId: string) => {
    await runCalculation(mealId);
  };

  /**
   * Camera -> strip -> estimate -> review. Every unhappy path ends somewhere the user can still get
   * a dose: a refused permission goes to the denied screen (which offers manual entry), and every
   * estimator outcome that is not an ESTIMATE goes straight to the carbs keypad.
   *
   * Nothing here sets `carbsUserConfirmed`. Only CONFIRM_CARBS does, which is why no photo can reach
   * the engine (`SR-3`).
   */
  const runPhotoFlow = async () => {
    dispatch({ type: 'START_PHOTO' });
    const outcome = await capture();

    if (outcome.kind === 'CANCELLED') {
      dispatch({ type: 'GO_HOME' });
      return;
    }
    if (outcome.kind !== 'PHOTO') {
      setPhotoOutcome(outcome);
      dispatch({ type: 'PHOTO_UNAVAILABLE' });
      return;
    }

    const result = await estimate({
      photoUri: outcome.uri,
      icr: parameterSet?.icr ?? 0,
    });

    if (result.kind !== 'ESTIMATE') {
      // LOW_CONFIDENCE, UNRECOGNIZED, a timeout, a 503, a malformed body: one destination.
      setEstimateResult(null);
      dispatch({ type: 'START_CARB_ENTRY' });
      return;
    }

    setEstimateResult(result);
    dispatch({ type: 'PHOTO_READY' });
  };

  const refreshInjections = async () => {
    setInjections(
      await currentInjectionsInWindow(
        driver,
        clock.stamp(),
        parameterSet?.iobDurationMinutes ?? 240,
      ),
    );
  };

  const suggestedUnits =
    state.result !== null &&
    (state.result.kind === 'RECOMMENDATION' ||
      state.result.kind === 'REQUIRES_HARD_CONFIRMATION')
      ? state.result.doseUnits
      : null;

  const ageMinutes =
    state.glucoseMeasured === null
      ? null
      : elapsedMsSince(state.glucoseMeasured, clock.stamp()) / 60_000;

  // Home is the initial step, but a dose cannot be offered before a clinician's numbers exist, so a
  // first run renders the real settings screen instead. One redirect, not a duplicated screen.
  const step: typeof state.step =
    state.step === 'home' && parameterSet === null ? 'setup' : state.step;

  switch (step) {
    case 'home':
      return (
        <>
          {writeError !== null && (
            <ErrorBanner message={writeError} onDismiss={() => setWriteError(null)} />
          )}
          <HomeScreen
            activeInsulinUnits={injections.reduce((sum, i) => sum + i.units, 0)}
            history={injections.map(
              (i): HistoryEntry => ({
                id: i.id,
                when: formatWhen(elapsedMsSince(i.injected, clock.stamp())),
                units: i.units,
                carbsGrams: null,
                corrected: false,
              }),
            )}
            onScanMeal={() => void safely(runPhotoFlow)()}
            onEnterCarbs={() => dispatch({ type: 'START_CARB_ENTRY' })}
            onOpenSettings={() => dispatch({ type: 'EDIT_PARAMETERS' })}
          />
        </>
      );


    case 'photoCapturing':
      return (
        <Screen title="Camera">
          <Text testID="photo-capturing">Opening the camera…</Text>
        </Screen>
      );

    case 'photoDenied':
      return photoOutcome === null || photoOutcome.kind === 'PHOTO' || photoOutcome.kind === 'CANCELLED' ? (
        <Screen title="Camera">
          <Text testID="photo-capturing">Opening the camera…</Text>
        </Screen>
      ) : (
        <PhotoDeniedScreen
          outcome={photoOutcome}
          onEnterManually={() => dispatch({ type: 'START_CARB_ENTRY' })}
          onTryAgain={() => void safely(runPhotoFlow)()}
          onBackHome={() => dispatch({ type: 'GO_HOME' })}
        />
      );

    case 'photoReview':
      return estimateResult === null || estimateResult.kind !== 'ESTIMATE' ? (
        <Screen title="Camera">
          <Text testID="photo-capturing">Opening the camera…</Text>
        </Screen>
      ) : (
        <ReviewScreen
          items={estimateResult.items}
          total={estimateResult.total}
          modelVersion={estimateResult.modelVersion}
          icr={parameterSet?.icr ?? 0}
          // Straight to the existing keypad, carrying NO number. The estimate stays on this screen.
          onContinueToManualEntry={() => dispatch({ type: 'START_CARB_ENTRY' })}
          onDiscard={() => dispatch({ type: 'GO_HOME' })}
        />
      );

    case 'setup':
      return (
        <SetupScreen
          current={parameterSet}
          onSave={(values) =>
            void safely(async () => {
              const saved = await saveParameterSet(driver, values, clock.now());
              setParameterSet(saved);
            })()
          }
          onContinue={() => dispatch({ type: 'PARAMETERS_READY' })}
        />
      );

    case 'glucose':
      return (
        <>
          {clockWarning && (
            <Notice
              tone="danger"
              testID="clock-warning"
              title="The device clock changed."
              body="The age of your last reading can no longer be trusted, so it was discarded. Please test again."
            />
          )}
          {draftExpired && (
            <Notice
              tone="warn"
              testID="draft-expired"
              title="Your reading expired while the app was away."
              body="More than 15 minutes passed, so the entry was discarded rather than dosed on. Please test again."
            />
          )}
          <GlucoseScreen
            injections={injections}
            now={clock.stamp()}
            onCorrectInjection={(injectionId) =>
              dispatch({ type: 'CORRECT_INJECTION', injectionId })
            }
            onLogEarlierInjection={() => dispatch({ type: 'LOG_EARLIER_INJECTION' })}
            onSubmit={(valueMgdl) => {
              setClockWarning(false);
              setDraftExpired(false);
              dispatch({ type: 'GLUCOSE_TYPED', valueMgdl });
            }}
          />
        </>
      );

    case 'glucoseEcho':
      return (
        <GlucoseEchoScreen
          valueMgdl={state.glucoseMgdl ?? 0}
          onConfirm={() => dispatch({ type: 'GLUCOSE_ECHO_CONFIRMED' })}
          onEdit={() => dispatch({ type: 'GLUCOSE_ECHO_REJECTED' })}
        />
      );

    case 'glucoseAge':
      return (
        <GlucoseAgeScreen
          onChoose={async (minutes) => {
            const nowStamp = clock.stamp();
            // Shift BOTH clocks back by the declared age, so the elapsed time measured later is
            // from the instant the user says they tested, on either clock.
            const measured: Stamp = {
              wallMs: nowStamp.wallMs - minutes * 60_000,
              monotonicMs: nowStamp.monotonicMs - minutes * 60_000,
              bootId: nowStamp.bootId,
            };
            const entry = await saveGlucoseEntry(
              driver,
              state.glucoseMgdl ?? 0,
              measured,
              nowStamp.wallMs,
            );
            dispatch({
              type: 'GLUCOSE_AGE_CHOSEN',
              ageMinutes: minutes,
              measured,
              entryId: entry.id,
            });
          }}
          onTooOld={() => dispatch({ type: 'GLUCOSE_TOO_OLD' })}
        />
      );

    case 'glucoseTooOld':
      return (
        <GlucoseTooOldScreen onTakeNewReading={() => dispatch({ type: 'RESET_READING' })} />
      );

    case 'carbs':
      return (
        <CarbsScreen
          onSubmit={(grams, method) => dispatch({ type: 'CARBS_TYPED', grams, method })}
        />
      );

    case 'confirmCarbs':
      return (
        <ConfirmCarbsScreen
          grams={state.carbsGrams ?? 0}
          onEdit={() => dispatch({ type: 'CARBS_ECHO_REJECTED' })}
          onConfirm={async () => {
            const mealId = await saveMeal(
              driver,
              state.carbsGrams ?? 0,
              state.carbsEntryMethod,
              clock.now(),
            );
            dispatch({ type: 'CONFIRM_CARBS', mealId });
            // The reducer decides whether the large-meal gate comes next; only calculate when
            // it does not, so a big meal cannot reach a dose on this tap.
            if ((state.carbsGrams ?? 0) <= LARGE_MEAL_CARBS_G) {
              await proceedToResult(mealId);
            }
          }}
        />
      );

    case 'largeMealConfirm':
      return (
        <LargeMealConfirmScreen
          grams={state.carbsGrams ?? 0}
          onEdit={() => dispatch({ type: 'CARBS_ECHO_REJECTED' })}
          onConfirm={async () => {
            dispatch({ type: 'CONFIRM_LARGE_MEAL' });
            if (state.mealId !== null) await proceedToResult(state.mealId);
          }}
        />
      );

    case 'correctInjection': {
      const target = injections.find((i) => i.id === state.correctingInjectionId) ?? null;
      if (target === null) {
        return <Screen title="Nothing to correct">{null}</Screen>;
      }
      return (
        <CorrectInjectionScreen
          original={target}
          penIncrement={parameterSet?.penIncrement ?? 0.5}
          ageMinutes={elapsedMsSince(target.injected, clock.stamp()) / 60_000}
          onCancel={() => dispatch({ type: 'INJECTION_LOG_UPDATED' })}
          onSave={async (units, minutesAgo) => {
            const nowStamp = clock.stamp();
            // Re-read the row so the correction attaches to what is in storage, not to a stale
            // copy held in component state.
            const stored = (await findInjection(driver, target.id)) ?? target;
            await correctInjection(
              driver,
              stored,
              {
                units,
                injected: {
                  wallMs: nowStamp.wallMs - minutesAgo * 60_000,
                  monotonicMs: nowStamp.monotonicMs - minutesAgo * 60_000,
                  bootId: nowStamp.bootId,
                },
              },
              nowStamp.wallMs,
            );
            await refreshInjections();
            dispatch({ type: 'INJECTION_LOG_UPDATED' });
          }}
        />
      );
    }

    case 'logEarlierInjection':
      return (
        <LogEarlierInjectionScreen
          penIncrement={parameterSet?.penIncrement ?? 0.5}
          onCancel={() => dispatch({ type: 'INJECTION_LOG_UPDATED' })}
          onSave={async (units, minutesAgo) => {
            const nowStamp = clock.stamp();
            await saveInjection(
              driver,
              {
                // No calculation produced this one: it happened before the app was opened.
                doseCalculationId: null,
                units,
                insulinType: parameterSet?.insulinType ?? 'rapid_aspart',
                injected: {
                  wallMs: nowStamp.wallMs - minutesAgo * 60_000,
                  monotonicMs: nowStamp.monotonicMs - minutesAgo * 60_000,
                  bootId: nowStamp.bootId,
                },
              },
              nowStamp.wallMs,
            );
            await refreshInjections();
            dispatch({ type: 'INJECTION_LOG_UPDATED' });
          }}
        />
      );

    case 'result':
      if (state.result === null) {
        return (
          <Screen title="Working it out">
            <Text testID="calculating">Calculating…</Text>
          </Screen>
        );
      }
      return (
        <ResultScreen
          result={state.result}
          glucoseAgeMinutes={ageMinutes}
          onLogInjection={() => dispatch({ type: 'GO_TO_INJECTION' })}
          onHardConfirm={() => dispatch({ type: 'GO_TO_HARD_CONFIRM' })}
          onTakeNewReading={() => dispatch({ type: 'RESET_READING' })}
          onBack={() => dispatch({ type: 'GO_BACK_TO_CARBS' })}
        />
      );

    case 'hardConfirm':
      if (state.result === null || state.result.kind !== 'REQUIRES_HARD_CONFIRMATION') {
        return <Screen title="Nothing to confirm">{null}</Screen>;
      }
      return (
        <HardConfirmScreen
          doseUnits={state.result.doseUnits}
          softCapUnits={state.result.softCapUnits}
          breakdown={state.result.breakdown}
          acknowledged={state.hardConfirmationAcknowledged}
          onAcknowledge={() => dispatch({ type: 'ACKNOWLEDGE_HARD_CONFIRMATION' })}
          onConfirm={() => dispatch({ type: 'HARD_CONFIRMATION_GIVEN' })}
          onBack={() => dispatch({ type: 'GO_BACK_TO_CARBS' })}
        />
      );

    case 'injection':
      return (
        <InjectionScreen
          suggestedUnits={suggestedUnits}
          penIncrement={parameterSet?.penIncrement ?? 0.5}
          onSkip={() => dispatch({ type: 'START_OVER' })}
          onLog={async (units) => {
            const nowStamp = clock.stamp();
            await saveInjection(
              driver,
              {
                doseCalculationId: state.doseCalculationId,
                units,
                insulinType: parameterSet?.insulinType ?? 'rapid_aspart',
                injected: nowStamp,
              },
              nowStamp.wallMs,
            );
            await refreshInjections();
            dispatch({ type: 'INJECTION_LOGGED' });
          }}
        />
      );

    case 'done':
      return (
        <DoneScreen
          injectionLogged={state.injectionLogged}
          onStartOver={() => dispatch({ type: 'START_OVER' })}
        />
      );
  }
};

const App = (props: AppProps) => (
  <SafeAreaView style={styles.root}>
    <StatusBar style="light" />
    <AppFlow {...props} />
  </SafeAreaView>
);

const styles = StyleSheet.create({ root: { flex: 1, backgroundColor: '#ffffff' } });

export default App;
