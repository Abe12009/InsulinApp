/**
 * Client-generated UUIDs, so an offline insert needs no server round-trip and a replayed sync
 * is idempotent (docs/adr/0004).
 *
 * ## Why this is not a one-liner
 *
 * It used to be `crypto.getRandomValues(bytes)`, with a comment claiming "React Native and Node both
 * provide getRandomValues". **Node does; Hermes does not.** React Native 0.86 installs no `crypto`
 * global at all (`grep -rl getRandomValues node_modules/react-native/` finds nothing), so the app
 * crashed with `ReferenceError: Property 'crypto' doesn't exist` on its first database write - the
 * "Save settings" button - while all 140 Jest tests passed, because Node 19+ exposes WebCrypto
 * globally. The test environment had a capability the shipping runtime lacked.
 *
 * So the random source is resolved at call time, in order, from whatever the platform actually has:
 *
 *   1. `globalThis.crypto.getRandomValues` - Node and web
 *   2. `globalThis.expo.uuidv4` - the Expo native host function, present in Expo Go. Comes from
 *      `expo-modules-core`, already installed transitively, so this costs no new dependency.
 *   3. nothing - throw, loudly
 *
 * **Rung 3 is deliberate: there is no `Math.random()` fallback.** These ids are primary keys on
 * clinical rows meant to survive sync, so degrading silently to a weak PRNG would trade a loud crash
 * for quiet collision risk in the very records that exist to explain a past dose. A platform with no
 * random source is a platform this app should refuse to run on.
 *
 * Guarded by `tests/hermes.test.ts` (which fails against the old one-liner) and by
 * `no-restricted-globals` in `eslint.config.js`, which bans the bare globals that caused this while
 * still allowing the explicit `globalThis.x` feature detection below.
 */

interface ExpoUuidHost {
  uuidv4?: () => string;
}

const expoHost = (): ExpoUuidHost | undefined =>
  (globalThis as { expo?: ExpoUuidHost }).expo;

/** Assemble a v4 from 16 random bytes: set the version nibble and the variant bits. */
const uuidFromBytes = (bytes: Uint8Array): string => {
  bytes[6] = ((bytes[6] as number) & 0x0f) | 0x40; // version 4
  bytes[8] = ((bytes[8] as number) & 0x3f) | 0x80; // variant 10
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join('-');
};

export const newId = (): string => {
  const webCrypto = globalThis.crypto;
  if (typeof webCrypto?.getRandomValues === 'function') {
    const bytes = new Uint8Array(16);
    webCrypto.getRandomValues(bytes);
    return uuidFromBytes(bytes);
  }

  const nativeUuid = expoHost()?.uuidv4;
  if (typeof nativeUuid === 'function') {
    return nativeUuid();
  }

  throw new Error(
    'Cannot generate an id: no random source on this platform. Expected either ' +
      'globalThis.crypto.getRandomValues (Node, web) or globalThis.expo.uuidv4 (React Native). ' +
      'Refusing to fall back to Math.random() for a clinical record primary key - see src/ids.ts.',
  );
};
