/**
 * Build-time configuration, read from app.json's `extra` block.
 *
 * Deliberately NOT `process.env`: `no-restricted-globals` bans bare `process` because Hermes has no
 * such global (see src/ids.ts for the crash that rule exists to prevent). Expo's `extra` is the
 * supported way to get a value from app config into the bundle.
 *
 * An empty base URL is the normal state of this prototype and means "no backend": the estimate
 * client treats it as NOT_CONFIGURED and the app uses manual entry, which is the path that always
 * worked.
 */
import Constants from 'expo-constants';

const extra = (Constants.expoConfig?.extra ?? {}) as { apiBaseUrl?: string };

export const API_BASE_URL: string = (extra.apiBaseUrl ?? '').replace(/\/+$/, '');
