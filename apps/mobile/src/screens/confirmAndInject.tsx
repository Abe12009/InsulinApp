/**
 * The hard-confirmation step and the injection log.
 *
 * Hard confirmation is TWO deliberate interactions on a screen of its own: tick the
 * acknowledgement, then press the confirm button. There is no single-tap path from a
 * REQUIRES_HARD_CONFIRMATION result to logging an injection.
 */
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { BigEcho, BreakdownTable, Button, NumericField, Notice, Screen, colors } from '../components';
import type { Breakdown } from '@insuliscan/dosing-engine';

export const HardConfirmScreen = ({
  doseUnits,
  softCapUnits,
  breakdown,
  acknowledged,
  onAcknowledge,
  onConfirm,
  onCancel,
}: {
  doseUnits: number;
  softCapUnits: number;
  breakdown: Breakdown;
  acknowledged: boolean;
  onAcknowledge: () => void;
  onConfirm: () => void;
  onCancel: () => void;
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
      <Button label="Go back" tone="quiet" testID="hard-confirm-cancel" onPress={onCancel} />
    </Screen>
  </ScrollView>
);

/**
 * The only place an injection is recorded. The field is pre-filled with the suggested dose
 * because that is what the pen was most likely dialled to - but it is editable, echoed back,
 * and whatever is entered is what gets stored.
 */
export const InjectionScreen = ({
  suggestedUnits,
  onLog,
  onSkip,
}: {
  suggestedUnits: number | null;
  onLog: (units: number) => void;
  onSkip: () => void;
}) => {
  const [text, setText] = useState(suggestedUnits === null ? '' : suggestedUnits.toFixed(1));
  const parsed = /^\d{1,3}(\.\d{1,2})?$/.test(text.trim()) ? Number(text) : null;
  const valid = parsed !== null && parsed > 0 && parsed <= 100;
  const differs = suggestedUnits !== null && parsed !== null && parsed !== suggestedUnits;

  return (
    <ScrollView testID="injection-screen">
      <Screen title="Log what you injected">
        <Text style={styles.hint}>
          Enter the dose you actually dialled on the pen. It does not have to match the
          suggestion, and nothing is recorded until you tap the button.
        </Text>
        <NumericField
          label="Dose injected"
          unit="U"
          value={text}
          onChangeText={setText}
          testID="injection-input"
        />
        {parsed !== null && <BigEcho value={parsed} unit="units" testID="injection-echo" />}
        {differs && (
          <Notice
            tone="warn"
            testID="injection-differs"
            title="This differs from the suggested dose."
            body="That is fine - the log records what you actually took, not what was suggested."
          />
        )}
        <Button
          label="I injected this dose"
          disabled={!valid}
          testID="log-injection"
          onPress={() => parsed !== null && onLog(parsed)}
        />
        <Button
          label="I did not inject"
          tone="quiet"
          testID="skip-injection"
          onPress={onSkip}
        />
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
});
