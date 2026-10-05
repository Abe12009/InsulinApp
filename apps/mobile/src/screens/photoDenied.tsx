/**
 * What the user sees when the camera is refused, or missing, or failed.
 *
 * A screen rather than an alert, for one reason: **permission denial must not be a dead end.** The
 * manual path is not a consolation prize here - it is the only path that has ever produced a dose in
 * this app, and the camera is an accelerator on top of it. So this screen says that plainly and puts
 * the working route under the user's thumb.
 *
 * It also does not nag. If the platform says it will not ask again, the screen stops offering to try
 * and explains where the setting lives instead.
 */

import { ScrollView, StyleSheet, Text } from 'react-native';

import { Button, Card, Notice, PrototypeBanner, colors } from '../components';
import { space, type } from '../design/tokens';
import type { PhotoOutcome } from '../photo';

export interface PhotoDeniedScreenProps {
  outcome: Extract<PhotoOutcome, { kind: 'PERMISSION_DENIED' } | { kind: 'UNAVAILABLE' }>;
  onEnterManually: () => void;
  onTryAgain: () => void;
  onBackHome: () => void;
}

export const PhotoDeniedScreen = ({
  outcome,
  onEnterManually,
  onTryAgain,
  onBackHome,
}: PhotoDeniedScreenProps) => {
  const denied = outcome.kind === 'PERMISSION_DENIED';
  const canRetry = denied && outcome.canAskAgain;

  return (
    <ScrollView style={styles.screen} testID="photo-denied-screen">
      <PrototypeBanner />
      <Text style={styles.title}>{denied ? 'No camera access' : 'The camera did not work'}</Text>

      <Notice
        tone="warn"
        testID="photo-denied-reason"
        title={denied ? 'You have not given this app the camera.' : 'Something went wrong opening the camera.'}
        body={
          denied
            ? 'That is a reasonable choice and nothing is broken. The photo step is only a shortcut for entering carbohydrate.'
            : `The camera could not be used: ${outcome.kind === 'UNAVAILABLE' ? outcome.detail : ''}`
        }
      />

      <Card testID="photo-denied-manual">
        <Text style={styles.cardHeading}>Typing it in works exactly the same</Text>
        <Text style={styles.body}>
          The dose is worked out from the carbohydrate number, wherever it comes from. A photo only
          ever suggests that number - you type and confirm it either way.
        </Text>
      </Card>

      <Button label="Enter carbs myself" testID="photo-denied-manual-entry" onPress={onEnterManually} />

      {canRetry ? (
        <Button
          label="Try the camera again"
          tone="quiet"
          testID="photo-denied-retry"
          onPress={onTryAgain}
        />
      ) : (
        <Text style={styles.settingsHint} testID="photo-denied-settings-hint">
          {denied
            ? 'To change this, allow camera access for InsuliScan in your phone settings.'
            : 'If this keeps happening, use manual entry - it does not need the camera.'}
        </Text>
      )}

      <Button label="Back to home" tone="quiet" testID="photo-denied-home" onPress={onBackHome} />
    </ScrollView>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  title: { ...type.title, color: colors.ink, padding: space.lg },
  cardHeading: { ...type.heading, color: colors.ink, marginBottom: space.sm },
  body: { ...type.body, color: colors.ink, lineHeight: 22 },
  settingsHint: {
    ...type.body,
    fontSize: 15,
    color: colors.muted,
    paddingHorizontal: space.lg,
    paddingBottom: space.md,
    lineHeight: 21,
  },
});
