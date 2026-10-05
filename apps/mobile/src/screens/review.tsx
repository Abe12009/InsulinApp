/**
 * The photo-estimate review screen.
 *
 * Implements the six rules in `docs/cv-plan.md` section 2, "Making review real rather than
 * ceremonial". Each one is a deliberate piece of friction, and removing any of them turns this screen
 * into a rubber stamp:
 *
 * 1. **The range is the primary object.** `low - high` is large; the central value is small and
 *    parenthesised. A single number invites acceptance; a visible width invites a judgement.
 * 2. **No prefill.** This screen produces NO carbohydrate value. It ends by sending the user to the
 *    existing carbs keypad with an empty field, where the number is typed and goes through the
 *    decimal-slip echo as it always has.
 * 3. **Per-item acknowledgement, no accept-all.** Every item needs its own tap. There is deliberately
 *    no control that resolves more than one, and a test asserts that.
 * 4. **The dose consequence of the uncertainty**, at the user's own ratio - see `src/illustrative.ts`
 *    for why the app is allowed to do that division and what stops it becoming a dose.
 * 5. **What a photo cannot see**, as explicit prompts rather than assumptions.
 * 6. **The final number is typed, not tapped** - rule 2, from the other side.
 *
 * Nothing here reaches the engine. `SR-3` means only a human-confirmed number does, and the only
 * human-confirmed number is the one typed on the next screen.
 */

import { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { Badge, Button, Card, Notice, PrototypeBanner, colors } from '../components';
import { minTouchTarget, radius, space, tabularNums, type } from '../design/tokens';
import type { EstimateItem } from '../estimate';
import { formatIllustrativeRange, illustrativeUnitsRange } from '../illustrative';

/**
 * What a photograph cannot show. From cv-plan's "Known hard cases" and the `hidden_carb_risk` column
 * of the dietitian's draft dish list. Asked as questions, because assuming an answer is how a
 * reviewer stops reading.
 */
const BLIND_SPOTS = [
  'Oil or butter used in the cooking - invisible, and it changes nothing about carbs but everything about absorption.',
  'Sugar already stirred into a drink.',
  'A sauce thickened with flour or starch.',
  'A filling inside a pastry or a bread.',
  'How deep the food is. A photo sees area, not volume.',
];

export interface ReviewScreenProps {
  items: readonly EstimateItem[];
  total: { lowG: number; centralG: number; highG: number };
  modelVersion: string;
  /** The user's own ratio, for the illustrative band only. */
  icr: number;
  /** Goes to the normal carbs keypad, with an empty field. */
  onContinueToManualEntry: () => void;
  onDiscard: () => void;
}

export const ReviewScreen = ({
  items,
  total,
  modelVersion,
  icr,
  onContinueToManualEntry,
  onDiscard,
}: ReviewScreenProps) => {
  /** Index -> acknowledged. Starts all false: nothing is resolved until it is tapped. */
  const [acknowledged, setAcknowledged] = useState<boolean[]>(() => items.map(() => false));

  const outstanding = acknowledged.filter((done) => !done).length;
  const allResolved = outstanding === 0;
  const totalBand = illustrativeUnitsRange(total.lowG, total.highG, icr);

  return (
    <ScrollView style={styles.screen} testID="review-screen">
      <PrototypeBanner />
      <Text style={styles.title}>What the photo suggests</Text>

      <Notice
        tone="warn"
        testID="review-not-a-dose"
        title="This is a guess, not a measurement."
        body="Nothing here has been entered yet. Check each item, then type the carbohydrate total yourself on the next screen."
      />

      {items.map((item, index) => {
        const band = illustrativeUnitsRange(item.carbs.lowG, item.carbs.highG, icr);
        const done = acknowledged[index] === true;
        return (
          <Card key={`${item.label}-${index}`} testID={`review-item-${index}`}>
            <View style={styles.itemHead}>
              <Text style={styles.itemLabel}>{item.label}</Text>
              {done && <Badge label="checked" tone="ok" testID={`review-item-${index}-checked`} />}
            </View>
            <Text style={styles.quantity}>{item.quantity}</Text>

            {/* Rule 1: the range is the headline, the central value is a footnote. */}
            <Text style={styles.range} testID={`review-item-${index}-range`}>
              {item.carbs.lowG.toFixed(0)} – {item.carbs.highG.toFixed(0)} g
            </Text>
            <Text style={styles.central} testID={`review-item-${index}-central`}>
              (middle guess {item.carbs.centralG.toFixed(0)} g)
            </Text>
            <Text style={styles.band} testID={`review-item-${index}-band`}>
              {formatIllustrativeRange(band)}
            </Text>
            <Text style={styles.basis}>
              {item.basis === 'model_estimate'
                ? 'The model guessed this amount from the picture.'
                : 'Based on something countable in the picture.'}
            </Text>

            {/* Rule 3: one tap per item. No control here resolves any other item. */}
            <Button
              label={done ? 'Checked - tap to un-check' : 'I have looked at this one'}
              tone={done ? 'quiet' : 'action'}
              testID={`review-item-${index}-ack`}
              onPress={() =>
                setAcknowledged((prev) => prev.map((was, i) => (i === index ? !was : was)))
              }
            />
          </Card>
        );
      })}

      <Card testID="review-total">
        <Text style={styles.cardHeading}>All of it together</Text>
        <Text style={styles.range} testID="review-total-range">
          {total.lowG.toFixed(0)} – {total.highG.toFixed(0)} g
        </Text>
        <Text style={styles.central}>(middle guess {total.centralG.toFixed(0)} g)</Text>
        {/* Rule 4: the uncertainty in units, which is the form a person can actually judge. */}
        <Text style={styles.band} testID="review-total-band">
          {formatIllustrativeRange(totalBand)}
        </Text>
        <Text style={styles.bandNote}>
          That spread is what the uncertainty costs you in insulin. It is not a dose and is not
          rounded to anything your pen can dial.
        </Text>
      </Card>

      <Card testID="review-blind-spots">
        <Text style={styles.cardHeading}>A photo cannot see</Text>
        {BLIND_SPOTS.map((spot) => (
          <Text key={spot} style={styles.blindSpot}>
            • {spot}
          </Text>
        ))}
        <Text style={styles.bandNote}>
          If any of these apply, the real figure is higher than the picture suggests.
        </Text>
      </Card>

      {!allResolved && (
        <Text style={styles.outstanding} testID="review-outstanding">
          {outstanding} of {items.length} still to look at.
        </Text>
      )}

      {/* Rule 2 and 6: this leads to the keypad, not to a dose, and carries no number with it. */}
      <Button
        label="Type the carbs myself"
        disabled={!allResolved}
        testID="review-continue"
        onPress={onContinueToManualEntry}
      />
      <Button label="Discard this photo" tone="quiet" testID="review-discard" onPress={onDiscard} />
      <Text style={styles.foot} testID="review-model-version">
        Estimate from {modelVersion}. The photo was not kept.
      </Text>
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  title: { ...type.title, color: colors.ink, padding: space.lg },
  cardHeading: { ...type.heading, color: colors.ink, marginBottom: space.sm },
  itemHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  itemLabel: { ...type.heading, color: colors.ink, flex: 1 },
  quantity: { ...type.label, color: colors.muted, marginTop: space.xs },
  range: { ...type.title, fontSize: 34, color: colors.ink, marginTop: space.md, ...tabularNums },
  central: { ...type.caption, color: colors.muted, ...tabularNums },
  band: { ...type.body, color: colors.action, marginTop: space.sm, ...tabularNums },
  bandNote: { ...type.caption, color: colors.muted, marginTop: space.sm, lineHeight: 17 },
  basis: { ...type.caption, color: colors.muted, marginTop: space.xs },
  blindSpot: { ...type.body, fontSize: 15, color: colors.ink, lineHeight: 21, marginBottom: space.xs },
  outstanding: {
    ...type.label,
    color: colors.warn,
    textAlign: 'center',
    paddingHorizontal: space.lg,
    paddingTop: space.sm,
    minHeight: minTouchTarget - 24,
  },
  foot: {
    ...type.caption,
    color: colors.muted,
    paddingHorizontal: space.lg,
    paddingBottom: space.xxl,
    borderRadius: radius.sm,
  },
});
