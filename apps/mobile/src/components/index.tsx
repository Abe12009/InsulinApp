/**
 * Shared UI pieces. Deliberately plain: this is a safety prototype, not a design exercise.
 */
import type { ReactNode } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import type { Breakdown } from '@insuliscan/dosing-engine';

import { BREAKDOWN_LABELS, PROTOTYPE_BANNER } from '../copy';

export const colors = {
  banner: '#7f1d1d',
  bannerText: '#fff5f5',
  warn: '#92400e',
  warnBg: '#fffbeb',
  danger: '#991b1b',
  dangerBg: '#fef2f2',
  ink: '#111827',
  muted: '#6b7280',
  line: '#e5e7eb',
  action: '#1d4ed8',
  disabled: '#9ca3af',
};

/** Shown on every screen that can display a dose or a verdict. */
export const PrototypeBanner = () => (
  <View style={styles.banner} testID="prototype-banner">
    <Text style={styles.bannerText}>{PROTOTYPE_BANNER}</Text>
  </View>
);

export const Screen = ({ title, children }: { title: string; children: ReactNode }) => (
  <View style={styles.screen}>
    <PrototypeBanner />
    <Text style={styles.title}>{title}</Text>
    {children}
  </View>
);

/**
 * The decimal-slip guard: the number is echoed back in large type with its unit, and the user
 * must say it is right before it goes anywhere.
 */
export const BigEcho = ({
  value,
  unit,
  testID,
}: {
  value: number;
  unit: string;
  testID: string;
}) => (
  <View style={styles.echoBox}>
    <Text style={styles.echoValue} testID={testID}>
      {value}
    </Text>
    <Text style={styles.echoUnit}>{unit}</Text>
  </View>
);

export const Button = ({
  label,
  onPress,
  disabled,
  testID,
  tone = 'action',
}: {
  label: string;
  onPress: () => void;
  disabled?: boolean;
  testID: string;
  tone?: 'action' | 'quiet';
}) => (
  <Pressable
    accessibilityRole="button"
    accessibilityState={{ disabled: Boolean(disabled) }}
    testID={testID}
    onPress={onPress}
    disabled={disabled}
    style={[
      styles.button,
      tone === 'quiet' && styles.buttonQuiet,
      disabled === true && styles.buttonDisabled,
    ]}
  >
    <Text style={tone === 'quiet' ? styles.buttonQuietText : styles.buttonText}>{label}</Text>
  </Pressable>
);

/** A numeric field whose unit is always on screen - never a bare box. */
export const NumericField = ({
  label,
  unit,
  value,
  onChangeText,
  testID,
}: {
  label: string;
  unit: string;
  value: string;
  onChangeText: (text: string) => void;
  testID: string;
}) => (
  <View style={styles.fieldRow}>
    <Text style={styles.fieldLabel}>{label}</Text>
    <View style={styles.fieldInputRow}>
      <TextInput
        testID={testID}
        style={styles.input}
        keyboardType="decimal-pad"
        value={value}
        onChangeText={onChangeText}
        accessibilityLabel={`${label} in ${unit}`}
      />
      <Text style={styles.unit} testID={`${testID}-unit`}>
        {unit}
      </Text>
    </View>
  </View>
);

export const Notice = ({
  tone,
  title,
  body,
  testID,
}: {
  tone: 'warn' | 'danger';
  title: string;
  body: string;
  testID: string;
}) => (
  <View
    testID={testID}
    style={[styles.notice, tone === 'danger' ? styles.noticeDanger : styles.noticeWarn]}
  >
    <Text style={[styles.noticeTitle, tone === 'danger' && styles.noticeTitleDanger]}>
      {title}
    </Text>
    <Text style={styles.noticeBody}>{body}</Text>
  </View>
);

const fmt = (units: number): string => `${units.toFixed(2)} U`;

/** The engine shows its work; so does the screen. */
export const BreakdownTable = ({ breakdown }: { breakdown: Breakdown }) => (
  <View style={styles.breakdown} testID="breakdown">
    <Text style={styles.breakdownHeading}>How this was worked out</Text>
    {(
      [
        ['foodBolusUnits', breakdown.foodBolusUnits],
        ['correctionBolusUnits', breakdown.correctionBolusUnits],
        ['iobUnits', breakdown.iobUnits],
        ['iobSubtractedUnits', breakdown.iobSubtractedUnits],
        ['correctionAfterIobUnits', breakdown.correctionAfterIobUnits],
        ['subtotalUnits', breakdown.subtotalUnits],
        ['activityReductionUnits', breakdown.activityReductionUnits],
        ['preRoundingTotalUnits', breakdown.preRoundingTotalUnits],
        ['roundingAdjustmentUnits', breakdown.roundingAdjustmentUnits],
        ['totalUnits', breakdown.totalUnits],
      ] as const
    ).map(([key, value]) => (
      <View style={styles.breakdownRow} key={key}>
        <Text style={styles.breakdownLabel}>{BREAKDOWN_LABELS[key]}</Text>
        <Text style={styles.breakdownValue} testID={`breakdown-${key}`}>
          {fmt(value)}
        </Text>
      </View>
    ))}
    <Text style={styles.breakdownFoot}>
      Insulin duration {breakdown.iobDurationMinutes} min · reading {breakdown.glucoseAgeMinutes.toFixed(1)} min old
      {' · pen steps of '}
      {breakdown.penIncrementUnits} U
    </Text>
  </View>
);

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#ffffff' },
  banner: { backgroundColor: colors.banner, paddingVertical: 10, paddingHorizontal: 16 },
  bannerText: { color: colors.bannerText, fontWeight: '700', textAlign: 'center' },
  title: { fontSize: 22, fontWeight: '700', color: colors.ink, padding: 16 },
  echoBox: { alignItems: 'center', paddingVertical: 24 },
  echoValue: { fontSize: 64, fontWeight: '800', color: colors.ink },
  echoUnit: { fontSize: 18, color: colors.muted, marginTop: 4 },
  fieldRow: { paddingHorizontal: 16, paddingVertical: 8 },
  fieldLabel: { fontSize: 14, color: colors.muted, marginBottom: 4 },
  fieldInputRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  input: {
    flex: 1,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 8,
    padding: 12,
    fontSize: 24,
    color: colors.ink,
  },
  unit: { fontSize: 18, color: colors.ink, fontWeight: '600', minWidth: 56 },
  button: {
    backgroundColor: colors.action,
    margin: 16,
    marginBottom: 8,
    padding: 16,
    borderRadius: 10,
    alignItems: 'center',
  },
  buttonQuiet: { backgroundColor: 'transparent' },
  buttonDisabled: { backgroundColor: colors.disabled },
  buttonText: { color: '#ffffff', fontSize: 16, fontWeight: '700' },
  buttonQuietText: { color: colors.action, fontSize: 16, fontWeight: '600' },
  notice: { marginHorizontal: 16, marginVertical: 8, padding: 12, borderRadius: 8 },
  noticeWarn: { backgroundColor: colors.warnBg, borderWidth: 1, borderColor: colors.warn },
  noticeDanger: { backgroundColor: colors.dangerBg, borderWidth: 1, borderColor: colors.danger },
  noticeTitle: { fontWeight: '700', color: colors.warn, marginBottom: 4 },
  noticeTitleDanger: { color: colors.danger },
  noticeBody: { color: colors.ink, lineHeight: 20 },
  breakdown: { margin: 16, borderWidth: 1, borderColor: colors.line, borderRadius: 8, padding: 12 },
  breakdownHeading: { fontWeight: '700', color: colors.ink, marginBottom: 8 },
  breakdownRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 3 },
  breakdownLabel: { color: colors.muted, flex: 1 },
  breakdownValue: { color: colors.ink, fontVariant: ['tabular-nums'] },
  breakdownFoot: { color: colors.muted, fontSize: 12, marginTop: 8 },
});
