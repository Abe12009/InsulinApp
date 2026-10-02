/**
 * App-level thresholds that are NOT the engine's.
 *
 * Anything that changes a dose lives in @insuliscan/dosing-engine. What lives here is the
 * friction the UI adds on top: points where the app asks "are you sure?" without altering any
 * number.
 */

/**
 * Above this many grams the app demands an extra confirmation step.
 *
 * FLAGGED FOR CLINICIAN REVIEW. 150 g is an engineering guess at "unusually large single meal",
 * sitting well under the engine's 400 g refusal ceiling: the engine's bound catches typing slips,
 * this one catches a real-but-unusual meal that deserves a second look. A high-carb athlete or a
 * growing teenager may cross it routinely, in which case the friction is noise and the number
 * should move - or become per-profile.
 */
export const LARGE_MEAL_CARBS_G = 150;
