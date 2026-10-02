/**
 * The hard-confirmation step, the injection log, and the two correction paths.
 *
 * Hard confirmation is TWO deliberate interactions on a screen of its own: tick the
 * acknowledgement, then press the confirm button. There is no single-tap path from a
 * REQUIRES_HARD_CONFIRMATION result to logging an injection.
 */
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { Breakdown, PenIncrement } from '@insuliscan/dosing-engine';

import {
  BigEcho,
  BreakdownTable,
  Button,
  NumericField,
  Notice,
  Screen,
  colors,
} from '../components';
import { AgeChoices } from './age';
import type { LoggedInjection } from '../db/repo';

export const HardConfirmScreen = ({
  doseUnits,
  softCapUnits,
  breakdown,
  acknowledged,
  onAcknowledge,
  onConfirm,
  onBack,
}: {
  doseUnits: number;
  softCapUnits: number;
  breakdown: Breakdown;
  acknowledged: boolean;
  onAcknowledge: () => void;
  onConfirm: () => void;
  onBack: () => void;
}) => (
  <ScrollView testID="hard-confirm-screen">
    <Screen title="Confirm a large dose">
      <Notice
        tone="danger"
        testID="hard-confirm-notice"
        title={`${doseUnits.toFixed(1)} U is above the ${softCapUnits} U limit.`}
        body="Check the working below against your own numbers. If anything looks wrong, go back rather than confirming."
      />
      <BigEcho value={Number(doseUnits.toFixed(1))} unit="units" testID="hard-confirm-dose" />
      <BreakdownTable breakdown={breakdown} />
      <Pressable
        accessibilityRole="checkbox"
        accessibilityState={{ checked: acknowledged }}
        testID="acknowledge-checkbox"
        onPress={onAcknowledge}
        style={styles.checkRow}
      >
        <View style={[styles.checkbox, acknowledged && styles.checkboxOn]}>
          {acknowledged && <Text style={styles.checkMark}>✓</Text>}
        </View>
        <Text style={styles.checkLabel}>
          I have checked this dose and the numbers it came from.
        </Text>
      </Pressable>
      <Button
        label={`Confirm ${doseUnits.toFixed(1)} U`}
        disabled={!acknowledged}
        testID="hard-confirm-button"
        onPress={onConfirm}
      />
      <Button label="Change the carbs" tone="quiet" testID="back-to-carbs" onPress={onBack} />
    </Screen>
  </ScrollView>
);

/** Shared validation for a pen dose typed by hand. */
const parseDose = (
  text: string,
  increment: PenIncrement,
): { units: number | null; notAMultiple: boolean } => {
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(text.trim())) return { units: null, notAMultiple: false };
  const units = Number(text);
  if (!(units > 0 && units <= 100)) return { units: null, notAMultiple: false };
  // Exact for 0.5 and 1.0, both binary-representable (ADR 0003) - no epsilon needed. This is
  // validation against the user's own pen, not dose arithmetic: the engine still owns rounding.
  if (!Number.isInteger(units / increment)) return { units: null, notAMultiple: true };
  return { units, notAMultiple: false };
};

const IncrementNotice = ({ increment }: { increment: PenIncrement }) => (
  <Notice
    tone="warn"
    testID="increment-notice"
    title={`Your pen doses in ${increment} U steps.`}
    body={
      increment === 0.5
        ? 'Enter a multiple of 0.5 - for example 6.5 or 7.0, not 6.3.'
        : 'Enter a whole number of units - for example 6 or 7, not 6.5.'
    }
  />
);

/**
 * The only place an injection is recorded.
 *
 * The field starts EMPTY and the suggestion is shown as text beside it, never as a value in the
 * box. Prefilling anchors the user to the recommended number on the one screen whose purpose is
 * to record what they actually did.
 */
export const InjectionScreen = ({
  suggestedUnits,
  penIncrement,
  onLog,
  onSkip,
}: {
  suggestedUnits: number | null;
  penIncrement: PenIncrement;
  onLog: (units: number) => void;
  onSkip: () => void;
}) => {
  const [text, setText] = useState('');
  const { units, notAMultiple } = parseDose(text, penIncrement);
  const differs = suggestedUnits !== null && units !== null && units !== suggestedUnits;

  return (
    <ScrollView testID="injection-screen">
      <Screen title="Log what you injected">
        <Text style={styles.hint}>
          Enter the dose you actually dialled on the pen. Nothing is recorded until you tap the
          button.
        </Text>
        {suggestedUnits !== null && (
          <Text style={styles.suggestion} testID="suggested-dose-text">
            For reference, the suggestion was {suggestedUnits.toFixed(1)} U. Type what you took,
            not what was suggested.
          </Text>
        )}
        <NumericField
          label="Dose injected"
          unit="U"
          value={text}
          onChangeText={setText}
          testID="injection-input"
        />
        {notAMultiple && <IncrementNotice increment={penIncrement} />}
        {units !== null && <BigEcho value={units} unit="units" testID="injection-echo" />}
        {differs && suggestedUnits !== null && units !== null && (
          <View testID="injection-differs" style={styles.compare}>
            <Text style={styles.compareTitle}>This differs from the suggested dose.</Text>
            <View style={styles.compareRow}>
              <Text style={styles.compareLabel}>Suggested</Text>
              <Text style={styles.compareValue} testID="compare-suggested">
                {suggestedUnits.toFixed(1)} U
              </Text>
            </View>
            <View style={styles.compareRow}>
              <Text style={styles.compareLabel}>You injected</Text>
              <Text style={styles.compareValue} testID="compare-entered">
                {units.toFixed(1)} U
              </Text>
            </View>
            <Text style={styles.compareFoot}>
              That is fine - the log records what you actually took.
            </Text>
          </View>
        )}
        <Button
          label="I injected this dose"
          disabled={units === null}
          testID="log-injection"
          onPress={() => units !== null && onLog(units)}
        />
        <Button label="I did not inject" tone="quiet" testID="skip-injection" onPress={onSkip} />
      </Screen>
    </ScrollView>
  );
};

/**
 * Correcting a logged injection. Writes a NEW row referencing the original; the original stays as
 * recorded, because it is what the user believed at the time.
 */
export const CorrectInjectionScreen = ({
  original,
  penIncrement,
  ageMinutes,
  onSave,
  onCancel,
}: {
  original: LoggedInjection;
  penIncrement: PenIncrement;
  ageMinutes: number;
  onSave: (units: number, minutesAgo: number) => void;
  onCancel: () => void;
}) => {
  const [text, setText] = useState('');
  const [minutesAgo, setMinutesAgo] = useState<number | null>(null);
  const { units, notAMultiple } = parseDose(text, penIncrement);

  return (
    <ScrollView testID="correct-injection-screen">
      <Screen title="Correct this injection">
        <Notice
          tone="warn"
          testID="correction-explainer"
          title={`Recorded: ${original.units.toFixed(1)} U, ${Math.floor(Math.max(0, ageMinutes))} min ago.`}
          body="The original entry is kept - a correction is added alongside it, so the history stays honest. Enter the dose and the time that were actually right."
        />
        <NumericField
          label="Dose actually injected"
          unit="U"
          value={text}
          onChangeText={setText}
          testID="correction-units-input"
        />
        {notAMultiple && <IncrementNotice increment={penIncrement} />}
        {units !== null && <BigEcho value={units} unit="units" testID="correction-echo" />}
        <Text style={styles.hint}>When was it actually injected?</Text>
        <AgeChoices selected={minutesAgo} onChoose={setMinutesAgo} testIdPrefix="correction-age" />
        <Button
          label="Save this correction"
          disabled={units === null || minutesAgo === null}
          testID="save-correction"
          onPress={() => units !== null && minutesAgo !== null && onSave(units, minutesAgo)}
        />
        <Button label="Cancel" tone="quiet" testID="cancel-correction" onPress={onCancel} />
      </Screen>
    </ScrollView>
  );
};

/** Logging an injection that happened before the app was opened. */
export const LogEarlierInjectionScreen = ({
  penIncrement,
  onSave,
  onCancel,
}: {
  penIncrement: PenIncrement;
  onSave: (units: number, minutesAgo: number) => void;
  onCancel: () => void;
}) => {
  const [text, setText] = useState('');
  const [minutesAgo, setMinutesAgo] = useState<number | null>(null);
  const { units, notAMultiple } = parseDose(text, penIncrement);

  return (
    <ScrollView testID="log-earlier-screen">
      <Screen title="Log an earlier injection">
        <Text style={styles.hint}>
          For a dose you took before opening the app. It will count towards the insulin still
          working when the next dose is worked out.
        </Text>
        <NumericField
          label="Dose injected"
          unit="U"
          value={text}
          onChangeText={setText}
          testID="earlier-units-input"
        />
        {notAMultiple && <IncrementNotice increment={penIncrement} />}
        {units !== null && <BigEcho value={units} unit="units" testID="earlier-echo" />}
        <Text style={styles.hint}>How long ago?</Text>
        <AgeChoices selected={minutesAgo} onChoose={setMinutesAgo} testIdPrefix="earlier-age" />
        <Button
          label="Save this injection"
          disabled={units === null || minutesAgo === null}
          testID="save-earlier"
          onPress={() => units !== null && minutesAgo !== null && onSave(units, minutesAgo)}
        />
        <Button label="Cancel" tone="quiet" testID="cancel-earlier" onPress={onCancel} />
      </Screen>
    </ScrollView>
  );
};

export const DoneScreen = ({
  injectionLogged,
  onStartOver,
}: {
  injectionLogged: boolean;
  onStartOver: () => void;
}) => (
  <Screen title={injectionLogged ? 'Injection logged' : 'Nothing logged'}>
    <Text style={styles.hint} testID="done-summary">
      {injectionLogged
        ? 'Saved on this device only. Nothing is sent anywhere.'
        : 'No injection was recorded. The dose calculation is still saved.'}
    </Text>
    <Button label="Start over" testID="start-over" onPress={onStartOver} />
  </Screen>
);

const styles = StyleSheet.create({
  hint: { paddingHorizontal: 16, color: colors.muted, lineHeight: 20, paddingBottom: 8 },
  suggestion: { paddingHorizontal: 16, color: colors.ink, lineHeight: 20, paddingBottom: 8 },
  checkRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingHorizontal: 16,
    paddingVertical: 12,
  },
  checkbox: {
    width: 28,
    height: 28,
    borderRadius: 6,
    borderWidth: 2,
    borderColor: colors.danger,
    alignItems: 'center',
    justifyContent: 'center',
  },
  checkboxOn: { backgroundColor: colors.danger },
  checkMark: { color: '#ffffff', fontWeight: '800' },
  checkLabel: { flex: 1, color: colors.ink, lineHeight: 20 },
  compare: {
    marginHorizontal: 16,
    marginVertical: 8,
    padding: 12,
    borderRadius: 8,
    backgroundColor: colors.warnBg,
    borderWidth: 1,
    borderColor: colors.warn,
  },
  compareTitle: { fontWeight: '700', color: colors.warn, marginBottom: 8 },
  compareRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 2 },
  compareLabel: { color: colors.muted },
  compareValue: { color: colors.ink, fontWeight: '700' },
  compareFoot: { color: colors.ink, marginTop: 8, lineHeight: 20 },
});
