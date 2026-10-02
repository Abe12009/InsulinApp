/**
 * The "how long ago?" picker, shared by the glucose reading and the injection log paths.
 *
 * Minutes-ago rather than a time picker: it is the quantity the 15-minute staleness rule actually
 * uses, and it asks the user nothing they have to compute from a clock face.
 */
import { StyleSheet, Text, View } from 'react-native';

import { Button, colors } from '../components';

export const AGE_CHOICES = [0, 5, 10, 15, 30, 60, 120, 180] as const;

export const AgeChoices = ({
  selected,
  onChoose,
  testIdPrefix,
  choices = AGE_CHOICES,
}: {
  selected: number | null;
  onChoose: (minutes: number) => void;
  testIdPrefix: string;
  choices?: readonly number[];
}) => (
  <View>
    {choices.map((minutes) => (
      <Button
        key={minutes}
        label={label(minutes)}
        tone={selected === minutes ? 'action' : 'quiet'}
        testID={`${testIdPrefix}-${minutes}`}
        onPress={() => onChoose(minutes)}
      />
    ))}
    {selected !== null && (
      <Text style={styles.chosen} testID={`${testIdPrefix}-chosen`}>
        {label(selected)}
      </Text>
    )}
  </View>
);

const label = (minutes: number): string => {
  if (minutes === 0) return 'Just now';
  if (minutes < 60) return `${minutes} minutes ago`;
  const hours = minutes / 60;
  return hours === 1 ? '1 hour ago' : `${hours} hours ago`;
};

const styles = StyleSheet.create({
  chosen: { paddingHorizontal: 16, color: colors.ink, fontWeight: '700' },
});
