/**
 * The home screen.
 *
 * Three jobs: offer the two ways into a calculation, say how much insulin is still working, and show
 * what was logged recently. It computes nothing - active insulin arrives already summed by
 * `activeInsulinEvents`, which is the same figure the engine is given, so the screen cannot disagree
 * with the dose.
 *
 * "Scan meal" now runs the photo path. It still cannot reach a dose: the estimate is advisory, the
 * review screen carries no number forward, and the carbohydrate figure is typed on the existing
 * keypad exactly as it was before a camera existed.
 */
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
  onScanMeal: () => void;
  onEnterCarbs: () => void;
  onOpenSettings: () => void;
}

export const HomeScreen = ({
  activeInsulinUnits,
  history,
  onScanMeal,
  onEnterCarbs,
  onOpenSettings,
}: HomeScreenProps) => {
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

      <Button label="Scan meal" tone="accent" testID="scan-meal" onPress={onScanMeal} />
      <Notice
        tone="accent"
        testID="scan-is-a-guess"
        title="A photo only suggests a number."
        body="You check what it found and then type the carbohydrate yourself. The photo is not kept and never sets the dose on its own."
      />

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
