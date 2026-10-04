/**
 * Shared UI pieces, built from `src/design/tokens.ts`.
 *
 * Still deliberately plain - this is a safety prototype - but the values now have names, so a screen
 * cannot quietly invent a seventh font size. Three things here are safety behaviour rather than
 * styling and are marked where they appear: the prototype banner, the always-visible unit on
 * `NumericField`, and `BigEcho`, which is the decimal-slip guard.
 */
import { useState, type ReactNode } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import type { Breakdown } from '@insuliscan/dosing-engine';

import { BREAKDOWN_LABELS, PROTOTYPE_BANNER } from '../copy';
import { colors, minTouchTarget, radius, space, tabularNums, type } from '../design/tokens';

export { colors } from '../design/tokens';

/**
 * Shown on every screen that can display a dose or a verdict. NOT decoration - it is the only thing
 * standing between this prototype and someone treating its output as advice.
 */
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
  tone?: 'action' | 'quiet' | 'accent';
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
      tone === 'accent' && styles.buttonAccent,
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
  tone: 'warn' | 'danger' | 'ok' | 'accent';
  title: string;
  body: string;
  testID: string;
}) => (
  <View testID={testID} style={[styles.notice, noticeTone[tone].box]}>
    <Text style={[styles.noticeTitle, noticeTone[tone].title]}>{title}</Text>
    <Text style={styles.noticeBody}>{body}</Text>
  </View>
);

// ---------------------------------------------------------------------------------------------
// Added for the design pass. All presentational - none of them decides anything.
// ---------------------------------------------------------------------------------------------

export const Card = ({
  children,
  testID,
}: {
  children: ReactNode;
  testID?: string;
}) => (
  <View style={styles.card} testID={testID}>
    {children}
  </View>
);

/** A big number with its label and unit. Used for active insulin on the home screen. */
export const Stat = ({
  label,
  value,
  unit,
  testID,
}: {
  label: string;
  value: string;
  unit: string;
  testID: string;
}) => (
  <View style={styles.stat}>
    <Text style={styles.statLabel}>{label}</Text>
    <View style={styles.statValueRow}>
      <Text style={styles.statValue} testID={testID}>
        {value}
      </Text>
      <Text style={styles.statUnit}>{unit}</Text>
    </View>
  </View>
);

/**
 * Heading plus toggle. Used for the dose breakdown, so the dose itself is not competing with ten
 * rows of arithmetic - while the arithmetic stays one tap away and still exists.
 */
export const Collapsible = ({
  heading,
  defaultOpen = false,
  testID,
  children,
}: {
  heading: string;
  defaultOpen?: boolean;
  testID: string;
  children: ReactNode;
}) => {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <View style={styles.collapsible}>
      <Pressable
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        testID={testID}
        onPress={() => setOpen((wasOpen) => !wasOpen)}
        style={styles.collapsibleHeader}
      >
        <Text style={styles.collapsibleHeading}>{heading}</Text>
        <Text style={styles.collapsibleChevron}>{open ? '−' : '+'}</Text>
      </Pressable>
      {open && children}
    </View>
  );
};

export const ListRow = ({
  left,
  right,
  sub,
  testID,
}: {
  left: string;
  right?: string;
  sub?: string;
  testID?: string;
}) => (
  <View style={styles.listRow} testID={testID}>
    <View style={styles.listRowLeft}>
      <Text style={styles.listRowText}>{left}</Text>
      {sub !== undefined && <Text style={styles.listRowSub}>{sub}</Text>}
    </View>
    {right !== undefined && (
      <Text style={styles.listRowRight} testID={testID === undefined ? undefined : `${testID}-value`}>
        {right}
      </Text>
    )}
  </View>
);

export const Badge = ({
  label,
  tone = 'muted',
  testID,
}: {
  label: string;
  tone?: 'muted' | 'warn' | 'danger' | 'ok';
  testID?: string;
}) => (
  <View style={[styles.badge, badgeTone[tone].box]} testID={testID}>
    <Text style={[styles.badgeText, badgeTone[tone].text]}>{label}</Text>
  </View>
);

/** Plain-language explanation above a setting. Onboarding, not help text nobody opens. */
export const ExplainerCard = ({
  heading,
  body,
  testID,
}: {
  heading: string;
  body: string;
  testID?: string;
}) => (
  <View style={styles.explainer} testID={testID}>
    <Text style={styles.explainerHeading}>{heading}</Text>
    <Text style={styles.explainerBody}>{body}</Text>
  </View>
);

/**
 * Surfaced when a write fails. Before this existed, every storage failure was an unhandled promise
 * rejection: a red box in Expo Go and a silent no-op in a release build.
 */
export const ErrorBanner = ({
  message,
  onDismiss,
  testID = 'error-banner',
}: {
  message: string;
  onDismiss: () => void;
  testID?: string;
}) => (
  <View style={styles.errorBanner} testID={testID}>
    <Text style={styles.errorBannerText}>{message}</Text>
    <Pressable accessibilityRole="button" testID={`${testID}-dismiss`} onPress={onDismiss}>
      <Text style={styles.errorBannerDismiss}>Dismiss</Text>
    </Pressable>
  </View>
);

const fmt = (units: number): string => `${units.toFixed(2)} U`;

/** The engine shows its work; so does the screen. */
export const BreakdownTable = ({ breakdown }: { breakdown: Breakdown }) => (
  <View style={styles.breakdown} testID="breakdown">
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
      Insulin duration {breakdown.iobDurationMinutes} min · reading{' '}
      {breakdown.glucoseAgeMinutes.toFixed(1)} min old
      {' · pen steps of '}
      {breakdown.penIncrementUnits} U
    </Text>
  </View>
);

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.surface },
  banner: { backgroundColor: colors.banner, paddingVertical: space.sm + 2, paddingHorizontal: space.lg },
  bannerText: { color: colors.bannerText, fontWeight: '700', textAlign: 'center' },
  title: { ...type.title, color: colors.ink, padding: space.lg },

  echoBox: { alignItems: 'center', paddingVertical: space.xl },
  echoValue: { ...type.display, fontSize: 64, color: colors.ink, ...tabularNums },
  echoUnit: { fontSize: 18, color: colors.muted, marginTop: space.xs },

  fieldRow: { paddingHorizontal: space.lg, paddingVertical: space.sm },
  fieldLabel: { ...type.label, color: colors.muted, marginBottom: space.xs },
  fieldInputRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  input: {
    flex: 1,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.sm,
    padding: space.md,
    minHeight: minTouchTarget,
    fontSize: 24,
    color: colors.ink,
    ...tabularNums,
  },
  unit: { fontSize: 18, color: colors.ink, fontWeight: '600', minWidth: 56 },

  button: {
    backgroundColor: colors.action,
    margin: space.lg,
    marginBottom: space.sm,
    padding: space.lg,
    minHeight: minTouchTarget,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
  },
  buttonQuiet: { backgroundColor: 'transparent' },
  buttonAccent: { backgroundColor: colors.accent },
  buttonDisabled: { backgroundColor: colors.disabled },
  buttonText: { color: colors.actionText, fontSize: 16, fontWeight: '700' },
  buttonQuietText: { color: colors.action, fontSize: 16, fontWeight: '600' },

  notice: { marginHorizontal: space.lg, marginVertical: space.sm, padding: space.md, borderRadius: radius.sm, borderWidth: 1 },
  noticeTitle: { fontWeight: '700', marginBottom: space.xs },
  noticeBody: { color: colors.ink, lineHeight: 20 },

  card: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.md,
    padding: space.lg,
    marginHorizontal: space.lg,
    marginBottom: space.md,
  },

  stat: { alignItems: 'flex-start' },
  statLabel: { ...type.label, color: colors.muted },
  statValueRow: { flexDirection: 'row', alignItems: 'baseline', gap: space.sm, marginTop: space.xs },
  statValue: { ...type.title, fontSize: 36, color: colors.ink, ...tabularNums },
  statUnit: { ...type.body, color: colors.muted },

  collapsible: {
    marginHorizontal: space.lg,
    marginBottom: space.md,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.sm,
  },
  collapsibleHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: space.md,
    minHeight: minTouchTarget,
  },
  collapsibleHeading: { ...type.label, color: colors.ink },
  collapsibleChevron: { ...type.heading, color: colors.muted },

  listRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: space.md,
    borderTopWidth: 1,
    borderTopColor: colors.line,
    gap: space.md,
  },
  listRowLeft: { flex: 1 },
  listRowText: { ...type.body, color: colors.ink },
  listRowSub: { ...type.caption, color: colors.muted, marginTop: 2 },
  listRowRight: { ...type.body, fontWeight: '700', color: colors.ink, ...tabularNums },

  badge: { borderRadius: radius.pill, paddingHorizontal: space.md, paddingVertical: space.xs, borderWidth: 1 },
  badgeText: { ...type.caption, fontWeight: '700' },

  explainer: {
    backgroundColor: colors.bg,
    borderRadius: radius.sm,
    padding: space.md,
    marginHorizontal: space.lg,
    marginTop: space.md,
  },
  explainerHeading: { ...type.label, color: colors.ink, marginBottom: space.xs },
  explainerBody: { ...type.body, fontSize: 15, color: colors.muted, lineHeight: 21 },

  errorBanner: {
    backgroundColor: colors.dangerBg,
    borderColor: colors.danger,
    borderWidth: 1,
    borderRadius: radius.sm,
    margin: space.lg,
    padding: space.md,
    gap: space.sm,
  },
  errorBannerText: { color: colors.danger, fontWeight: '600', lineHeight: 20 },
  errorBannerDismiss: { color: colors.action, fontWeight: '700', minHeight: minTouchTarget - 20 },

  breakdown: { paddingHorizontal: space.md, paddingBottom: space.md },
  breakdownRow: { flexDirection: 'row', justifyContent: 'space-between', paddingVertical: 3 },
  breakdownLabel: { color: colors.muted, flex: 1 },
  breakdownValue: { color: colors.ink, ...tabularNums },
  breakdownFoot: { color: colors.muted, ...type.caption, marginTop: space.sm },
});

const noticeTone = {
  warn: {
    box: { backgroundColor: colors.warnBg, borderColor: colors.warn },
    title: { color: colors.warn },
  },
  danger: {
    box: { backgroundColor: colors.dangerBg, borderColor: colors.danger },
    title: { color: colors.danger },
  },
  ok: {
    box: { backgroundColor: colors.okBg, borderColor: colors.ok },
    title: { color: colors.ok },
  },
  accent: {
    box: { backgroundColor: colors.accentBg, borderColor: colors.accent },
    title: { color: colors.accent },
  },
} as const;

const badgeTone = {
  muted: { box: { backgroundColor: colors.bg, borderColor: colors.line }, text: { color: colors.muted } },
  warn: { box: { backgroundColor: colors.warnBg, borderColor: colors.warn }, text: { color: colors.warn } },
  danger: { box: { backgroundColor: colors.dangerBg, borderColor: colors.danger }, text: { color: colors.danger } },
  ok: { box: { backgroundColor: colors.okBg, borderColor: colors.ok }, text: { color: colors.ok } },
} as const;
