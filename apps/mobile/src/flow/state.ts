/**
 * The linear wizard, as one typed reducer.
 *
 * ponytail: no navigation library. The flow is strictly linear with no history and no deep
 * links, so a reducer is smaller and far easier to test than expo-router. Switch to
 * expo-router when there are tabs, a log screen, or back-navigation worth preserving.
 *
 * Two rules are encoded here rather than left to the screens:
 *   - `carbsUserConfirmed` can only become true via CONFIRM_CARBS
 *   - RESET_READING clears glucose AND carbs, so nothing is ever carried into a new attempt
 */
import type { DoseResult } from '@insuliscan/dosing-engine';

export type Step =
  | 'setup'
  | 'glucose'
  | 'glucoseEcho'
  | 'glucoseAge'
  | 'carbs'
  | 'confirmCarbs'
  | 'result'
  | 'hardConfirm'
  | 'injection'
  | 'done';

export interface FlowState {
  step: Step;
  /** null until entered. NEVER carried over from a previous pass. */
  glucoseMgdl: number | null;
  glucoseAgeMinutes: number | null;
  glucoseMeasuredAt: number | null;
  glucoseEntryId: string | null;
  carbsGrams: number | null;
  carbsEntryMethod: 'keypad' | 'slider';
  carbsUserConfirmed: boolean;
  mealId: string | null;
  result: DoseResult | null;
  doseCalculationId: string | null;
  hardConfirmationAcknowledged: boolean;
  injectionLogged: boolean;
}

export const initialState: FlowState = {
  step: 'setup',
  glucoseMgdl: null,
  glucoseAgeMinutes: null,
  glucoseMeasuredAt: null,
  glucoseEntryId: null,
  carbsGrams: null,
  carbsEntryMethod: 'keypad',
  carbsUserConfirmed: false,
  mealId: null,
  result: null,
  doseCalculationId: null,
  hardConfirmationAcknowledged: false,
  injectionLogged: false,
};

export type FlowAction =
  | { type: 'PARAMETERS_READY' }
  | { type: 'EDIT_PARAMETERS' }
  | { type: 'GLUCOSE_TYPED'; valueMgdl: number }
  | { type: 'GLUCOSE_ECHO_REJECTED' }
  | { type: 'GLUCOSE_ECHO_CONFIRMED' }
  | { type: 'GLUCOSE_AGE_CHOSEN'; ageMinutes: number; measuredAt: number; entryId: string }
  | { type: 'CARBS_TYPED'; grams: number; method: 'keypad' | 'slider' }
  | { type: 'CARBS_ECHO_REJECTED' }
  | { type: 'CONFIRM_CARBS'; mealId: string }
  | { type: 'RESULT_READY'; result: DoseResult; doseCalculationId: string }
  | { type: 'GO_TO_HARD_CONFIRM' }
  | { type: 'ACKNOWLEDGE_HARD_CONFIRMATION' }
  | { type: 'HARD_CONFIRMATION_GIVEN' }
  | { type: 'GO_TO_INJECTION' }
  | { type: 'INJECTION_LOGGED' }
  | { type: 'RESET_READING' }
  | { type: 'START_OVER' };

export const reduce = (state: FlowState, action: FlowAction): FlowState => {
  switch (action.type) {
    case 'PARAMETERS_READY':
      return { ...state, step: 'glucose' };

    case 'EDIT_PARAMETERS':
      return { ...state, step: 'setup' };

    case 'GLUCOSE_TYPED':
      return { ...state, step: 'glucoseEcho', glucoseMgdl: action.valueMgdl };

    case 'GLUCOSE_ECHO_REJECTED':
      // Back to the field, and the rejected value does not survive.
      return { ...state, step: 'glucose', glucoseMgdl: null };

    case 'GLUCOSE_ECHO_CONFIRMED':
      return { ...state, step: 'glucoseAge' };

    case 'GLUCOSE_AGE_CHOSEN':
      return {
        ...state,
        step: 'carbs',
        glucoseAgeMinutes: action.ageMinutes,
        glucoseMeasuredAt: action.measuredAt,
        glucoseEntryId: action.entryId,
      };

    case 'CARBS_TYPED':
      return {
        ...state,
        step: 'confirmCarbs',
        carbsGrams: action.grams,
        carbsEntryMethod: action.method,
        carbsUserConfirmed: false,
      };

    case 'CARBS_ECHO_REJECTED':
      return { ...state, step: 'carbs', carbsGrams: null, carbsUserConfirmed: false };

    case 'CONFIRM_CARBS':
      // The only transition that sets carbsUserConfirmed. The engine refuses without it.
      return { ...state, step: 'result', carbsUserConfirmed: true, mealId: action.mealId };

    case 'RESULT_READY':
      return { ...state, result: action.result, doseCalculationId: action.doseCalculationId };

    case 'GO_TO_HARD_CONFIRM':
      // Navigating to the review screen is NOT the confirmation. Keep these two separate or
      // the "deliberate second step" collapses into one tap.
      return { ...state, step: 'hardConfirm', hardConfirmationAcknowledged: false };

    case 'ACKNOWLEDGE_HARD_CONFIRMATION':
      return { ...state, hardConfirmationAcknowledged: true };

    case 'HARD_CONFIRMATION_GIVEN':
      return { ...state, step: 'injection' };

    case 'GO_TO_INJECTION':
      return { ...state, step: 'injection' };

    case 'INJECTION_LOGGED':
      return { ...state, step: 'done', injectionLogged: true };

    case 'RESET_READING':
      // After a lockout or a stale reading: glucose AND carbs go, so nothing is prefilled.
      return {
        ...initialState,
        step: 'glucose',
      };

    case 'START_OVER':
      return { ...initialState, step: 'glucose' };
  }
};
