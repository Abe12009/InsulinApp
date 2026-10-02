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
import { SafeAreaView, StyleSheet, Text } from 'react-native';
import { StatusBar } from 'expo-status-bar';

import { clockIsUntrustworthy, clock as defaultClock, minutesBetween } from './src/clock';
import type { Clock } from './src/clock';
import { Notice, Screen } from './src/components';
import { ENGINE_VERSION, requestDose } from './src/engine';
import { newId } from './src/ids';
import type { SqlDriver } from './src/db/driver';
import {
  getCurrentParameterSet,
  migrate,
  saveDoseCalculation,
  saveGlucoseEntry,
  saveInjection,
  saveMeal,
  saveParameterSet,
} from './src/db/repo';
import type { ParameterSet } from './src/db/repo';
import { initialState, reduce } from './src/flow/state';
import {
  CarbsScreen,
  ConfirmCarbsScreen,
  GlucoseAgeScreen,
  GlucoseEchoScreen,
  GlucoseScreen,
  SetupScreen,
} from './src/screens/entry';
import { DoneScreen, HardConfirmScreen, InjectionScreen } from './src/screens/confirmAndInject';
import { ResultScreen } from './src/screens/ResultScreen';

export interface AppProps {
  /** Injected in tests; the real app opens expo-sqlite in `index.ts`'s render. */
  driver?: SqlDriver;
  clock?: Clock;
}

export const AppFlow = ({ driver, clock = defaultClock }: AppProps) => {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [parameterSet, setParameterSet] = useState<ParameterSet | null>(null);
  const [ready, setReady] = useState(false);
  const [clockWarning, setClockWarning] = useState(false);
  /** Guards against persisting the same calculation twice if the screen re-renders. */
  const persistedCalculation = useRef<string | null>(null);

  useEffect(() => {
    if (!driver) return;
    let cancelled = false;
    void (async () => {
      await migrate(driver);
      const existing = await getCurrentParameterSet(driver);
      if (cancelled) return;
      setParameterSet(existing);
      setReady(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [driver]);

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
      state.glucoseMeasuredAt === null ||
      state.carbsGrams === null
    ) {
      return;
    }
    const now = clock.now();
    const { input, result } = await requestDose(driver, {
      parameterSet,
      glucoseMgdl: state.glucoseMgdl,
      glucoseMeasuredAt: state.glucoseMeasuredAt,
      carbsGrams: state.carbsGrams,
      carbsUserConfirmed: true,
      now,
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

  const suggestedUnits =
    state.result !== null &&
    (state.result.kind === 'RECOMMENDATION' ||
      state.result.kind === 'REQUIRES_HARD_CONFIRMATION')
      ? state.result.doseUnits
      : null;

  const ageMinutes =
    state.glucoseMeasuredAt === null
      ? null
      : minutesBetween(state.glucoseMeasuredAt, clock.now());

  switch (state.step) {
    case 'setup':
      return (
        <SetupScreen
          current={parameterSet}
          onSave={async (values) => {
            const saved = await saveParameterSet(driver, values, clock.now());
            setParameterSet(saved);
          }}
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
          <GlucoseScreen
            onSubmit={(valueMgdl) => {
              setClockWarning(false);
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
            const now = clock.now();
            const measuredAt = now - minutes * 60_000;
            const entry = await saveGlucoseEntry(
              driver,
              state.glucoseMgdl ?? 0,
              measuredAt,
              now,
            );
            dispatch({
              type: 'GLUCOSE_AGE_CHOSEN',
              ageMinutes: minutes,
              measuredAt,
              entryId: entry.id,
            });
          }}
        />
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
            await runCalculation(mealId);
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
          onCancel={() => dispatch({ type: 'RESET_READING' })}
        />
      );

    case 'injection':
      return (
        <InjectionScreen
          suggestedUnits={suggestedUnits}
          onSkip={() => dispatch({ type: 'START_OVER' })}
          onLog={async (units) => {
            const now = clock.now();
            await saveInjection(
              driver,
              {
                doseCalculationId: state.doseCalculationId,
                units,
                insulinType: parameterSet?.insulinType ?? 'rapid_aspart',
                injectedAt: now,
              },
              now,
            );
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
