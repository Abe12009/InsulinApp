/**
 * The home screen.
 *
 * Three jobs: offer the two ways into a calculation, say how much insulin is still working, and show
 * what was logged recently. It computes nothing - active insulin arrives already summed by
 * `activeInsulinEvents`, which is the same figure the engine is given, so the screen cannot disagree
 * with the dose.
 *
 * "Scan meal" is NOT wired. It is rendered prominently because the design has to account for it, and
 * tapping it explains that the analyser does not exist rather than doing nothing. A button that
 * silently fails is a defect; one that explains itself is a placeholder.
 */
import { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import {
  Badge,
  Button,
  Card,
  ListRow,
  Notice,
  PrototypeBanner,
  Stat,
  colors,
} from '../components';
import { space, type } from '../design/tokens';

export interface HistoryEntry {
  id: string;
  /** Pre-formatted by the caller: the screen does no time arithmetic. */
  when: string;
  units: number;
  /** null means "not known here", and renders as nothing rather than as a claim. */
  carbsGrams: number | null;
  corrected: boolean;
}

export interface HomeScreenProps {
  activeInsulinUnits: number;
  history: readonly HistoryEntry[];
  onEnterCarbs: () => void;
  onOpenSettings: () => void;
}

export const HomeScreen = ({
  activeInsulinUnits,
  history,
  onEnterCarbs,
  onOpenSettings,
}: HomeScreenProps) => {
  const [scanExplained, setScanExplained] = useState(false);

  return (
    <ScrollView style={styles.screen} testID="home-screen">
      <PrototypeBanner />

      <Text style={styles.title}>InsuliScan</Text>

      <Card testID="active-insulin-card">
        <Stat
          label="Insulin still active"
          value={activeInsulinUnits.toFixed(1)}
          unit="units"
          testID="active-insulin"
        />
        <Text style={styles.statNote}>
          {activeInsulinUnits === 0
            ? 'Nothing you have logged is still working.'
            : 'From the doses you logged. It reduces a correction, not a meal dose.'}
        </Text>
      </Card>

      <Button
        label="Scan meal"
        tone="accent"
        testID="scan-meal"
        onPress={() => setScanExplained(true)}
      />
      {scanExplained && (
        <Notice
          tone="accent"
          testID="scan-not-built"
          title="The meal camera is not built yet."
          body="Nothing analyses a photo in this prototype. Enter the carbohydrate grams yourself below - that is the only path that produces a dose suggestion."
        />
      )}

      <Button label="Enter carbs manually" testID="enter-carbs" onPress={onEnterCarbs} />

      <Card testID="history-card">
        <Text style={styles.cardHeading}>Recent injections</Text>
        {history.length === 0 ? (
          <Text style={styles.empty} testID="history-empty">
            Nothing logged yet.
          </Text>
        ) : (
          history.map((entry) => (
            <ListRow
              key={entry.id}
              testID={`history-${entry.id}`}
              left={entry.when}
              {...(entry.carbsGrams === null ? {} : { sub: `${entry.carbsGrams} g of carbs` })}
              right={`${entry.units.toFixed(1)} U`}
            />
          ))
        )}
        {history.some((entry) => entry.corrected) && (
          <View style={styles.badgeRow}>
            <Badge label="includes a corrected entry" tone="muted" testID="history-corrected" />
          </View>
        )}
      </Card>

      <Button
        label="Therapy settings"
        tone="quiet"
        testID="open-settings"
        onPress={onOpenSettings}
      />
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  title: { ...type.title, color: colors.ink, padding: space.lg },
  cardHeading: { ...type.heading, color: colors.ink, marginBottom: space.xs },
  statNote: { ...type.caption, color: colors.muted, marginTop: space.sm, lineHeight: 17 },
  empty: { ...type.body, color: colors.muted, paddingVertical: space.sm },
  badgeRow: { flexDirection: 'row', marginTop: space.md },
});
