/**
 * Camera capture, permission handling, and the on-device metadata strip.
 *
 * ## Two layers of EXIF removal, on purpose
 *
 * This module re-encodes the photo through `expo-image-manipulator` before anything else sees it, so
 * GPS coordinates never leave the phone. The server strips again
 * (`apps/api/insuliscan_api/vision/exif.py`) because a client-side control is not a server-side
 * guarantee - the client could be an old build, or a replayed request, or curl.
 *
 * **Unverified:** that `expo-image-manipulator` actually drops EXIF from a real camera photo. It is a
 * native module, so under Jest it is mocked, and there is no device here. The server-side strip is
 * tested at byte level and is why this being unproven is survivable rather than fatal. See the
 * session notes.
 *
 * ## Permission denial is a destination, not an error
 *
 * Every refusal returns a typed outcome rather than throwing. A denied camera permission is a normal
 * thing a person may choose, and the app's answer is to point at manual entry - the path that worked
 * before the camera existed.
 */

import * as ImageManipulator from 'expo-image-manipulator';
import * as ImagePicker from 'expo-image-picker';

export type PhotoOutcome =
  | { kind: 'PHOTO'; uri: string }
  /** The user said no. Offer manual entry; do not ask again in a loop. */
  | { kind: 'PERMISSION_DENIED'; canAskAgain: boolean }
  /** The user backed out of the camera. Silent - not a failure worth a screen. */
  | { kind: 'CANCELLED' }
  /** No camera, or the native module is missing. Also just manual entry. */
  | { kind: 'UNAVAILABLE'; detail: string };

/** Re-encode quality. Lower is faster to upload; high enough that food is still legible. */
const JPEG_QUALITY = 0.7;

/**
 * Longest edge, in pixels. A vision model does not need 4000 px of a plate, and a smaller upload is
 * faster on a phone connection and cheaper to send.
 */
const MAX_EDGE_PX = 1536;

export interface PhotoDeps {
  picker?: Pick<typeof ImagePicker, 'requestCameraPermissionsAsync' | 'launchCameraAsync'>;
  manipulate?: (uri: string) => Promise<string>;
}

/**
 * Re-encode, which is what removes the metadata: the manipulator writes a fresh JPEG containing only
 * pixels, so EXIF, GPS and any maker notes are not carried across.
 */
const defaultManipulate = async (uri: string): Promise<string> => {
  const context = ImageManipulator.ImageManipulator.manipulate(uri);
  const rendered = await context.resize({ width: MAX_EDGE_PX }).renderAsync();
  const saved = await rendered.saveAsync({
    compress: JPEG_QUALITY,
    format: ImageManipulator.SaveFormat.JPEG,
  });
  return saved.uri;
};

export const capturePhoto = async ({
  picker = ImagePicker,
  manipulate = defaultManipulate,
}: PhotoDeps = {}): Promise<PhotoOutcome> => {
  let permission;
  try {
    permission = await picker.requestCameraPermissionsAsync();
  } catch (error) {
    return { kind: 'UNAVAILABLE', detail: describe(error) };
  }

  if (!permission.granted) {
    return { kind: 'PERMISSION_DENIED', canAskAgain: permission.canAskAgain !== false };
  }

  let result;
  try {
    result = await picker.launchCameraAsync({
      // EXIF is dropped by the re-encode below regardless; asking for it not to be attached in the
      // first place means it is not written to the cache file either.
      exif: false,
      quality: 1,
      allowsEditing: false,
    });
  } catch (error) {
    return { kind: 'UNAVAILABLE', detail: describe(error) };
  }

  if (result.canceled || result.assets.length === 0) {
    return { kind: 'CANCELLED' };
  }

  const original = result.assets[0]?.uri;
  if (original === undefined) {
    return { kind: 'UNAVAILABLE', detail: 'the camera returned no image' };
  }

  try {
    return { kind: 'PHOTO', uri: await manipulate(original) };
  } catch (error) {
    // A failed re-encode must NOT fall back to the original file: that would send an unstripped
    // photo, which is the one outcome this module exists to prevent.
    return { kind: 'UNAVAILABLE', detail: `could not strip metadata: ${describe(error)}` };
  }
};

const describe = (error: unknown): string =>
  error instanceof Error ? error.message : String(error);
