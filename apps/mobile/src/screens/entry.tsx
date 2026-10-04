/**
 * The entry screens: parameters, glucose (with its echo and age question), carbs, and the
 * carb confirmation.
 *
 * Two rules run through all of them:
 *   - a number typed by the user is echoed back in large type before it is used anywhere
 *   - nothing is ever prefilled from a previous pass; every field starts empty
 */
import { useState } from 'react';
import Slider from '@react-native-community/slider';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { BigEcho, Button, ExplainerCard, Notice, NumericField, Screen, colors } from '../components';
import type { LoggedInjection, ParameterSet } from '../db/repo';
import { elapsedMsSince, formatAge } from '../clock';
import type { Stamp } from '../clock';
import { LARGE_MEAL_CARBS_G } from '../thresholds';

const parseNumber = (text: string): number | null => {
  if (!/^\d{1,5}(\.\d{1,2})?$/.test(text.trim())) return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
};

// --------------------------------------------------------------------------------------

export interface SetupScreenProps {
  current: ParameterSet | null;
  onSave: (values: {
    icr: number;
    isf: number;
    targetGlucoseMgdl: number;
    penIncrement: 0.5 | 1;
    insulinType: string;
    iobDurationMinutes: number;
  }) => void;
  onContinue: () => void;
}

export const SetupScreen = ({ current, onSave, onContinue }: SetupScreenProps) => {
  const [icr, setIcr] = useState(current ? String(current.icr) : '');
  const [isf, setIsf] = useState(current ? String(current.isf) : '');
  const [target, setTarget] = useState(current ? String(current.targetGlucoseMgdl) : '');
  const [penIncrement, setPenIncrement] = useState<0.5 | 1>(current?.penIncrement ?? 0.5);

  const values = { icr: parseNumber(icr), isf: parseNumber(isf), target: parseNumber(target) };
  const complete = values.icr !== null && values.isf !== null && values.target !== null;

  return (
    <ScrollView>
      <Screen title="Your therapy settings">
        {current && (
          <Text style={styles.version} testID="parameter-version">
            Currently on version {current.version}. Saving creates version {current.version + 1} -
            earlier versions are kept so past doses stay explainable.
          </Text>
        )}
        {current === null && (
          <ExplainerCard
            testID="first-run-explainer"
            heading="These three numbers come from your clinician."
            body="The app does not work them out and cannot check them. If you are not sure what to enter, stop here and ask - a wrong number here makes every suggestion wrong."
          />
        )}
        <ExplainerCard
          testID="explain-icr"
          heading="Carb ratio"
          body="How many grams of carbohydrate one unit of insulin covers. A ratio of 10 means one unit per 10 g."
        />
        <NumericField
          label="Carb ratio (ICR)"
          unit="g / U"
          value={icr}
          onChangeText={setIcr}
          testID="icr-input"
        />
        <ExplainerCard
          testID="explain-isf"
          heading="Correction factor"
          body="How far one unit of insulin is expected to lower your glucose, in mg/dL. Only used when you are above target."
        />
        <NumericField
          label="Correction factor (ISF)"
          unit="mg/dL / U"
          value={isf}
          onChangeText={setIsf}
          testID="isf-input"
        />
        <ExplainerCard
          testID="explain-target"
          heading="Target glucose"
          body="The glucose level a correction aims for. Readings at or below it get no correction at all."
        />
        <NumericField
          label="Target glucose"
          unit="mg/dL"
          value={target}
          onChangeText={setTarget}
          testID="target-input"
        />
        <View style={styles.penRow}>
          <Text style={styles.fieldLabel}>Pen step size</Text>
          <View style={styles.penChoices}>
            {([0.5, 1] as const).map((step) => (
              <Button
                key={step}
                label={`${step} U`}
                tone={penIncrement === step ? 'action' : 'quiet'}
                testID={`pen-${step}`}
                onPress={() => setPenIncrement(step)}
              />
            ))}
          </View>
        </View>
        <Button
          label={current ? 'Save as a new version' : 'Save settings'}
          disabled={!complete}
          testID="save-parameters"
          onPress={() => {
            if (values.icr === null || values.isf === null || values.target === null) return;
            onSave({
              icr: values.icr,
              isf: values.isf,
              targetGlucoseMgdl: values.target,
              penIncrement,
              insulinType: 'rapid_aspart',
              iobDurationMinutes: 240,
            });
          }}
        />
        {current && (
          <Button
            label="Continue to glucose entry"
            tone="quiet"
            testID="continue-to-glucose"
            onPress={onContinue}
          />
        )}
      </Screen>
    </ScrollView>
  );
};

// --------------------------------------------------------------------------------------

export const GlucoseScreen = ({
  onSubmit,
  injections,
  now,
  onCorrectInjection,
  onLogEarlierInjection,
}: {
  onSubmit: (valueMgdl: number) => void;
  /** Every current injection still inside the insulin-action window - all are correctable. */
  injections: readonly LoggedInjection[];
  now: Stamp;
  onCorrectInjection: (injectionId: string) => void;
  onLogEarlierInjection: () => void;
}) => {
  // Deliberately starts empty on every pass - never seeded from the last reading.
  const [text, setText] = useState('');
  const parsed = parseNumber(text);
  return (
    <Screen title="Your glucose reading">
      <View style={styles.lastInjection} testID="injection-log">
        {injections.length === 0 ? (
          <Text style={styles.lastInjectionText} testID="injection-log-empty">
            No insulin still working.
          </Text>
        ) : (
          <>
            <Text style={styles.lastInjectionHeading}>Insulin still working</Text>
            {injections.map((injection, index) => (
              <View style={styles.injectionRow} key={injection.id}>
                <Text
                  style={styles.lastInjectionText}
                  testID={index === 0 ? 'last-injection-summary' : `injection-summary-${index}`}
                >
                  {injection.units.toFixed(1)} U,{' '}
                  {formatAge(elapsedMsSince(injection.injected, now) / 60_000)}
                </Text>
                <Button
                  label="Correct it"
                  tone="quiet"
                  testID={index === 0 ? 'correct-last-injection' : `correct-injection-${index}`}
                  onPress={() => onCorrectInjection(injection.id)}
                />
              </View>
            ))}
          </>
        )}
        <Button
          label="Log an earlier injection"
          tone="quiet"
          testID="log-earlier-injection"
          onPress={onLogEarlierInjection}
        />
      </View>
      <Text style={styles.hint}>
        This app works in mg/dL only. Enter exactly what the meter shows.
      </Text>
      <NumericField
        label="Glucose"
        unit="mg/dL"
        value={text}
        onChangeText={setText}
        testID="glucose-input"
      />
      <Button
        label="Next"
        disabled={parsed === null}
        testID="submit-glucose"
        onPress={() => parsed !== null && onSubmit(parsed)}
      />
    </Screen>
  );
};

export const GlucoseEchoScreen = ({
  valueMgdl,
  onConfirm,
  onEdit,
}: {
  valueMgdl: number;
  onConfirm: () => void;
  onEdit: () => void;
}) => (
  <Screen title="Is that right?">
    <BigEcho value={valueMgdl} unit="mg/dL" testID="glucose-echo" />
    <Text style={styles.hint}>
      Check the digits against your meter. A misplaced decimal point here changes the dose.
    </Text>
    <Button label={`Yes, ${valueMgdl} mg/dL`} testID="confirm-glucose" onPress={onConfirm} />
    <Button label="No, let me change it" tone="quiet" testID="edit-glucose" onPress={onEdit} />
  </Screen>
);

/** Only ages the engine will accept. Anything older takes the dead-end route instead. */
const USABLE_AGE_CHOICES = [0, 5, 10, 15] as const;

export const GlucoseAgeScreen = ({
  onChoose,
  onTooOld,
}: {
  onChoose: (ageMinutes: number) => void;
  onTooOld: () => void;
}) => (
  <Screen title="When was it taken?">
    <Text style={styles.hint}>
      A reading more than 15 minutes old cannot be used - glucose moves. This is asked rather
      than assumed because the app cannot know when you tested.
    </Text>
    {USABLE_AGE_CHOICES.map((minutes) => (
      <Button
        key={minutes}
        label={minutes === 0 ? 'Just now' : `${minutes} minutes ago`}
        testID={`age-${minutes}`}
        onPress={() => onChoose(minutes)}
      />
    ))}
    <Button
      label="More than 15 min ago"
      tone="quiet"
      testID="age-too-old"
      onPress={onTooOld}
    />
  </Screen>
);

/**
 * Dead end for a reading the app already knows is unusable.
 *
 * Nothing is stored and the engine is never called: a REFUSED result here would be the app
 * telling the user something it knew before it asked. There is also no honest `measured_at` to
 * record, because "more than 15 minutes" is not a time.
 */
export const GlucoseTooOldScreen = ({ onTakeNewReading }: { onTakeNewReading: () => void }) => (
  <Screen title="That reading is too old">
    <Notice
      tone="warn"
      testID="too-old-notice"
      title="A reading more than 15 minutes old cannot be dosed from."
      body="Your glucose may have moved a long way since then. Test again, and this time the result will be usable."
    />
    <Text style={styles.hint} testID="too-old-nothing-stored">
      Nothing has been saved and no dose has been worked out.
    </Text>
    <Button label="Take a new reading" testID="take-new-reading" onPress={onTakeNewReading} />
  </Screen>
);

// --------------------------------------------------------------------------------------

export const CarbsScreen = ({
  onSubmit,
}: {
  onSubmit: (grams: number, method: 'keypad' | 'slider') => void;
}) => {
  // Also starts empty every time: carbs are never carried over from the last meal.
  const [text, setText] = useState('');
  const [method, setMethod] = useState<'keypad' | 'slider'>('keypad');
  const parsed = parseNumber(text);
  return (
    <ScrollView>
      <Screen title="Carbohydrate in this meal">
        <Text style={styles.hint}>
          Entered by hand. There is no photo estimate in this prototype.
        </Text>
        <NumericField
          label="Carbs"
          unit="g"
          value={text}
          onChangeText={(next) => {
            setMethod('keypad');
            setText(next);
          }}
          testID="carbs-input"
        />
        <Text style={styles.sliderLabel}>Or adjust with the slider</Text>
        <Slider
          testID="carbs-slider"
          style={styles.slider}
          minimumValue={0}
          maximumValue={200}
          step={5}
          value={parsed ?? 0}
          onValueChange={(next: number) => {
            setMethod('slider');
            setText(String(next));
          }}
        />
        <Button
          label="Next"
          disabled={parsed === null}
          testID="submit-carbs"
          onPress={() => parsed !== null && onSubmit(parsed, method)}
        />
      </Screen>
    </ScrollView>
  );
};

export const ConfirmCarbsScreen = ({
  grams,
  onConfirm,
  onEdit,
}: {
  grams: number;
  onConfirm: () => void;
  onEdit: () => void;
}) => (
  <Screen title="Confirm the carbs">
    <BigEcho value={grams} unit="grams of carbohydrate" testID="carbs-echo" />
    <Notice
      tone="warn"
      testID="confirm-carbs-notice"
      title="No dose is calculated until you confirm this number."
      body="The dose is worked out from this figure, so check it before continuing."
    />
    <Button label={`These carbs are correct (${grams} g)`} testID="confirm-carbs" onPress={onConfirm} />
    <Button label="Change the amount" tone="quiet" testID="edit-carbs" onPress={onEdit} />
  </Screen>
);

/**
 * The extra gate for an unusually large meal. It sits AFTER the normal carb confirmation, so the
 * friction escalates with the size rather than replacing the standard step. Reached only through
 * the reducer, which decides on the grams - no screen can route around it.
 */
export const LargeMealConfirmScreen = ({
  grams,
  onConfirm,
  onEdit,
}: {
  grams: number;
  onConfirm: () => void;
  onEdit: () => void;
}) => (
  <ScrollView testID="large-meal-screen">
    <Screen title="Very large meal">
      <Notice
        tone="danger"
        testID="large-meal-notice"
        title={`${grams} g is more than ${LARGE_MEAL_CARBS_G} g of carbohydrate.`}
        body="A meal this size means a large dose. Check the number once more before a dose is worked out."
      />
      <BigEcho value={grams} unit="grams of carbohydrate" testID="large-meal-echo" />
      <Button
        label={`Yes, confirm ${grams} g`}
        testID="confirm-large-meal"
        onPress={onConfirm}
      />
      <Button label="Change the amount" tone="quiet" testID="edit-large-meal" onPress={onEdit} />
    </Screen>
  </ScrollView>
);

const styles = StyleSheet.create({
  lastInjection: {
    marginHorizontal: 16,
    marginBottom: 8,
    padding: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.line,
  },
  lastInjectionText: { color: colors.ink, fontWeight: '600' },
  lastInjectionHeading: { color: colors.muted, marginBottom: 4 },
  injectionRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  lastInjectionActions: { flexDirection: 'row', flexWrap: 'wrap' },
  hint: { paddingHorizontal: 16, color: colors.muted, lineHeight: 20, paddingBottom: 8 },
  version: { paddingHorizontal: 16, color: colors.muted, lineHeight: 20, paddingBottom: 8 },
  fieldLabel: { fontSize: 14, color: colors.muted, marginBottom: 4, paddingHorizontal: 16 },
  penRow: { paddingVertical: 8 },
  penChoices: { flexDirection: 'row' },
  sliderLabel: { paddingHorizontal: 16, color: colors.muted, paddingTop: 8 },
  slider: { marginHorizontal: 16 },
});
