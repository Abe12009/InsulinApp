/**
 * The Result screen, which must handle EVERY variant of the engine's union.
 *
 * The switch is exhaustive by type: `DoseResult` is a discriminated union, so adding a variant
 * to the engine makes this file fail to compile rather than silently falling through to a
 * blank screen. `LOCKOUT` and `REFUSED` carry no `doseUnits` field at all, so rendering a dose
 * for them is not merely avoided here - it is unrepresentable.
 */
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import type { DoseResult } from '@insuliscan/dosing-engine';

import {
  BreakdownTable,
  Button,
  Collapsible,
  Notice,
  PrototypeBanner,
  colors,
} from '../components';
import { REFUSAL_COPY, WARNING_COPY } from '../copy';

export interface ResultScreenProps {
  result: DoseResult;
  glucoseAgeMinutes: number | null;
  onLogInjection: () => void;
  onHardConfirm: () => void;
  onTakeNewReading: () => void;
  onBack: () => void;
}

export const ResultScreen = ({
  result,
  glucoseAgeMinutes,
  onLogInjection,
  onHardConfirm,
  onTakeNewReading,
  onBack,
}: ResultScreenProps) => (
  <ScrollView style={styles.screen} testID="result-screen">
    <PrototypeBanner />
    {glucoseAgeMinutes !== null && (
      <Text style={styles.age} testID="reading-age">
        Reading taken {glucoseAgeMinutes < 1 ? 'just now' : `${Math.floor(glucoseAgeMinutes)} min ago`}
      </Text>
    )}
    {renderVariant(result, { onLogInjection, onHardConfirm, onTakeNewReading, onBack })}
  </ScrollView>
);

const renderVariant = (
  result: DoseResult,
  actions: {
    onLogInjection: () => void;
    onHardConfirm: () => void;
    onTakeNewReading: () => void;
    onBack: () => void;
  },
) => {
  switch (result.kind) {
    case 'RECOMMENDATION':
      return (
        <View testID="variant-recommendation">
          <Text style={styles.label}>Suggested dose</Text>
          <View style={styles.doseBox}>
            <Text style={styles.dose} testID="dose-units">
              {result.doseUnits.toFixed(1)}
            </Text>
            <Text style={styles.doseUnit}>units</Text>
          </View>
          <Warnings result={result} />
          {/* Collapsed by default so the dose is not competing with ten rows of arithmetic. The
              arithmetic is one tap away and still complete - see SR-11. */}
          <Collapsible heading="How this was worked out" testID="breakdown-toggle">
            <BreakdownTable breakdown={result.breakdown} />
          </Collapsible>
          <Button
            label="I injected a dose"
            onPress={actions.onLogInjection}
            testID="go-to-injection"
          />
          <Button
            label="Change the carbs"
            tone="quiet"
            onPress={actions.onBack}
            testID="back-to-carbs"
          />
          <Text style={styles.foot}>
            Nothing is logged as injected until you tap that and enter what you actually dialled.
          </Text>
        </View>
      );

    case 'REQUIRES_HARD_CONFIRMATION':
      return (
        <View testID="variant-hard-confirmation">
          <Notice
            tone="danger"
            testID="cap-notice"
            title={`This is above the ${result.softCapUnits} unit safety limit.`}
            body="A dose this size needs a deliberate second confirmation. Read the breakdown first."
          />
          <Text style={styles.label}>Calculated dose</Text>
          <View style={styles.doseBox}>
            <Text style={styles.dose} testID="dose-units">
              {result.doseUnits.toFixed(1)}
            </Text>
            <Text style={styles.doseUnit}>units</Text>
          </View>
          <Warnings result={result} />
          {/* OPEN by default here: the notice above tells the user to read the breakdown first, so
              hiding it behind a tap would undercut the two-step confirmation. */}
          <Collapsible heading="How this was worked out" defaultOpen testID="breakdown-toggle">
            <BreakdownTable breakdown={result.breakdown} />
          </Collapsible>
          <Button
            label="Review this large dose"
            onPress={actions.onHardConfirm}
            testID="go-to-hard-confirm"
          />
          <Button
            label="Change the carbs"
            tone="quiet"
            onPress={actions.onBack}
            testID="back-to-carbs"
          />
        </View>
      );

    case 'LOCKOUT':
      return (
        <View testID="variant-lockout">
          <Notice
            tone="danger"
            testID="lockout-notice"
            title="Your glucose is low. No dose will be suggested."
            body={result.protocol.instruction}
          />
          <View style={styles.protocol}>
            <Text style={styles.protocolStep} testID="hypo-carbs">
              1. Take {result.protocol.fastCarbsGrams} g of fast-acting carbohydrate.
            </Text>
            <Text style={styles.protocolStep} testID="hypo-retest">
              2. Wait {result.protocol.retestInMinutes} minutes, then test again.
            </Text>
            <Text style={styles.protocolStep}>3. Do not take insulin now.</Text>
          </View>
          <Button
            label="Take a new reading"
            onPress={actions.onTakeNewReading}
            testID="take-new-reading"
          />
          <Button
            label="Change the carbs"
            tone="quiet"
            onPress={actions.onBack}
            testID="back-to-carbs"
          />
          <Text style={styles.foot}>
            You cannot get a dose from here without entering a fresh glucose reading - going back
            to the carbs will simply lock out again while your glucose is low.
          </Text>
        </View>
      );

    case 'REFUSED': {
      const copy = REFUSAL_COPY[result.reason];
      return (
        <View testID="variant-refused">
          <Notice tone="warn" testID="refusal-notice" title={copy.title} body={copy.fix} />
          <Text style={styles.reasonCode} testID="refusal-reason">
            {result.reason}
          </Text>
          <Button
            label="Start again with a fresh reading"
            onPress={actions.onTakeNewReading}
            testID="take-new-reading"
          />
        </View>
      );
    }
  }
};

const Warnings = ({
  result,
}: {
  result: Extract<DoseResult, { kind: 'RECOMMENDATION' | 'REQUIRES_HARD_CONFIRMATION' }>;
}) => (
  <>
    {result.breakdown.warnings.map((code) => (
      <Notice
        key={code}
        tone="warn"
        testID={`warning-${code}`}
        title={WARNING_COPY[code].title}
        body={WARNING_COPY[code].fix}
      />
    ))}
  </>
);

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: '#ffffff' },
  age: { textAlign: 'center', color: colors.muted, paddingTop: 12 },
  label: { textAlign: 'center', color: colors.muted, paddingTop: 16 },
  doseBox: { alignItems: 'center', paddingVertical: 8 },
  dose: { fontSize: 88, fontWeight: '800', color: colors.ink, fontVariant: ['tabular-nums'] },
  doseUnit: { fontSize: 18, color: colors.muted },
  protocol: { paddingHorizontal: 16, gap: 8, paddingVertical: 8 },
  protocolStep: { fontSize: 16, color: colors.ink, lineHeight: 22 },
  reasonCode: {
    textAlign: 'center',
    color: colors.muted,
    fontSize: 12,
    paddingBottom: 8,
  },
  foot: { color: colors.muted, paddingHorizontal: 16, paddingBottom: 24, fontSize: 13 },
});
