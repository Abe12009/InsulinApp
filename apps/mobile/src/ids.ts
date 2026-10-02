/**
 * Client-generated UUIDs, so an offline insert needs no server round-trip and a replayed sync
 * is idempotent (docs/adr/0004).
 */
export const newId = (): string => {
  const bytes = new Uint8Array(16);
  // expo-crypto would be another dependency; React Native and Node both provide getRandomValues.
  crypto.getRandomValues(bytes);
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
