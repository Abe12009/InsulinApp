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

import type { StoredStamp } from '../clock';

import { LARGE_MEAL_CARBS_G } from '../thresholds';

export type Step =
  | 'home'
  // The photo path. All three lead either to review or straight to manual carb entry; none of them
  // can reach a dose, because only CONFIRM_CARBS sets carbsUserConfirmed.
  | 'photoCapturing'
  | 'photoReview'
  | 'photoDenied'
  | 'setup'
  | 'glucose'
  | 'glucoseEcho'
  | 'glucoseAge'
  | 'glucoseTooOld'
  | 'carbs'
  | 'confirmCarbs'
  | 'largeMealConfirm'
  | 'correctInjection'
  | 'logEarlierInjection'
  | 'result'
  | 'hardConfirm'
  | 'injection'
  | 'done';

export interface FlowState {
  step: Step;
  /** null until entered. NEVER carried over from a previous pass. */
  glucoseMgdl: number | null;
  glucoseAgeMinutes: number | null;
  glucoseMeasured: StoredStamp | null;
  glucoseEntryId: string | null;
  carbsGrams: number | null;
  carbsEntryMethod: 'keypad' | 'slider';
  carbsUserConfirmed: boolean;
  mealId: string | null;
  result: DoseResult | null;
  doseCalculationId: string | null;
  hardConfirmationAcknowledged: boolean;
  injectionLogged: boolean;
  /** Which logged injection the correction screen is editing. */
  correctingInjectionId: string | null;
}

export const initialState: FlowState = {
  // Home is the entry point, but App redirects to 'setup' while no parameter set exists: you cannot
  // be offered a dose before a clinician's numbers are stored.
  step: 'home',
  glucoseMgdl: null,
  glucoseAgeMinutes: null,
  glucoseMeasured: null,
  glucoseEntryId: null,
  carbsGrams: null,
  carbsEntryMethod: 'keypad',
  carbsUserConfirmed: false,
  mealId: null,
  result: null,
  doseCalculationId: null,
  hardConfirmationAcknowledged: false,
  injectionLogged: false,
  correctingInjectionId: null,
};

export type FlowAction =
  | { type: 'GO_HOME' }
  | { type: 'START_CARB_ENTRY' }
  | { type: 'START_PHOTO' }
  | { type: 'PHOTO_READY' }
  | { type: 'PHOTO_UNAVAILABLE' }
  | { type: 'PARAMETERS_READY' }
  | { type: 'EDIT_PARAMETERS' }
  | { type: 'GLUCOSE_TYPED'; valueMgdl: number }
  | { type: 'GLUCOSE_ECHO_REJECTED' }
  | { type: 'GLUCOSE_ECHO_CONFIRMED' }
  | { type: 'GLUCOSE_AGE_CHOSEN'; ageMinutes: number; measured: StoredStamp; entryId: string }
  | { type: 'GLUCOSE_TOO_OLD' }
  | { type: 'CONFIRM_LARGE_MEAL' }
  | { type: 'GO_BACK_TO_CARBS' }
  | { type: 'CORRECT_INJECTION'; injectionId: string }
  | { type: 'LOG_EARLIER_INJECTION' }
  | { type: 'INJECTION_LOG_UPDATED' }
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
    case 'GO_HOME':
      // Clears the in-flight reading and carbs, like RESET_READING: returning home abandons an
      // attempt, and nothing from it may be carried into the next one.
      return {
        ...initialState,
        step: 'home',
      };

    case 'START_CARB_ENTRY':
      return { ...initialState, step: 'glucose' };

    // The photo path resets exactly like START_CARB_ENTRY: a new attempt may not inherit a reading
    // or a carb figure from an abandoned one.
    case 'START_PHOTO':
      return { ...initialState, step: 'photoCapturing' };

    case 'PHOTO_READY':
      return { ...state, step: 'photoReview' };

    case 'PHOTO_UNAVAILABLE':
      return { ...state, step: 'photoDenied' };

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

    case 'GLUCOSE_TOO_OLD':
      // Dead end on purpose: the app knows the reading is unusable, so it never stores it and
      // never asks the engine. Nothing is created on this path - not even a REFUSED result.
      return { ...state, step: 'glucoseTooOld', glucoseMgdl: null };

    case 'GLUCOSE_AGE_CHOSEN':
      return {
        ...state,
        step: 'carbs',
        glucoseAgeMinutes: action.ageMinutes,
        glucoseMeasured: action.measured,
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
      //
      // The large-meal gate is decided HERE rather than by a screen, so there is no route that
      // reaches a result without passing through it.
      return {
        ...state,
        step: (state.carbsGrams ?? 0) > LARGE_MEAL_CARBS_G ? 'largeMealConfirm' : 'result',
        carbsUserConfirmed: true,
        mealId: action.mealId,
      };

    case 'CONFIRM_LARGE_MEAL':
      return { ...state, step: 'result' };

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
      // The reading is SPENT. A dose has been taken on the back of it, so it must not produce a
      // second one - not via Back, not via a new calculation. Clearing it here rather than relying
      // on the screen graph means no future route can resurrect it.
      return {
        ...state,
        step: 'done',
        injectionLogged: true,
        glucoseMgdl: null,
        glucoseMeasured: null,
        glucoseAgeMinutes: null,
        glucoseEntryId: null,
      };

    case 'GO_BACK_TO_CARBS':
      // Back from a result must never leave the old verdict on screen, so the result is dropped
      // and the carbs with it. The READING is kept: re-measuring costs a test strip, and the
      // engine still rejects it on recompute if it has gone stale meanwhile.
      return {
        ...state,
        step: 'carbs',
        carbsGrams: null,
        carbsUserConfirmed: false,
        mealId: null,
        result: null,
        doseCalculationId: null,
        hardConfirmationAcknowledged: false,
      };

    case 'CORRECT_INJECTION':
      return { ...state, step: 'correctInjection', correctingInjectionId: action.injectionId };

    case 'LOG_EARLIER_INJECTION':
      return { ...state, step: 'logEarlierInjection' };

    case 'INJECTION_LOG_UPDATED':
      return { ...state, step: 'glucose', correctingInjectionId: null };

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
