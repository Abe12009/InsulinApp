/**
 * The ONE place the app divides carbohydrate by a carb ratio, and the reasons it is allowed to.
 *
 * ## The rule this bends
 *
 * This app does no dose arithmetic. The engine owns every number that could become a dose, and
 * `eslint.config.js` enforces it by banning the import of `roundToIncrement`. So a function here
 * that divides grams by ICR needs justifying rather than assuming.
 *
 * It exists because an estimate's *uncertainty* is meaningless in grams and concrete in units.
 * "55 to 95 g" is abstract; "roughly 3.7 to 6.3 U at your ratio" is a judgement a person can
 * actually make, and it is the difference between a review step that works and one that is
 * ceremonial (docs/cv-plan.md section 2, rule 4).
 *
 * ## Four bounds that keep it from becoming a dose
 *
 * 1. **It is not rounded to the pen increment.** A dialable dose is always a multiple of 0.5 or 1.0;
 *    this deliberately is not, so the figure visibly is not something you can dial. That is the
 *    single most important property in this file.
 * 2. **It has no correction, no IOB, no cap and no gate.** It is one division. It is not a dose and
 *    could not be mistaken for one by anything but a careless reader.
 * 3. **Its output feeds nothing.** No state, no storage, no engine input. It is rendered as text and
 *    then discarded; the number that reaches `calculateDose` is still one the user typed, under
 *    `SR-3`.
 * 4. **It is labelled** at every call site as an illustration of the range, never a suggestion.
 *
 * If a future change wants to round this, add to it, or store it, that is the signal it has stopped
 * being an illustration and become a second dose calculator. Don't.
 */

export interface IllustrativeRange {
  lowUnits: number;
  highUnits: number;
  /** True when the ratio was unusable, so a caller renders nothing rather than `Infinity`. */
  unavailable: boolean;
}

/**
 * The width of a carbohydrate range expressed in insulin units at the user's own ratio.
 *
 * Returns `unavailable` rather than throwing or producing a non-finite number: this is display-only
 * and a malformed ratio must degrade to showing nothing, never to showing `NaN U` next to a meal.
 */
export const illustrativeUnitsRange = (
  lowGrams: number,
  highGrams: number,
  icrGramsPerUnit: number,
): IllustrativeRange => {
  const usable =
    Number.isFinite(lowGrams) &&
    Number.isFinite(highGrams) &&
    Number.isFinite(icrGramsPerUnit) &&
    icrGramsPerUnit > 0 &&
    lowGrams >= 0 &&
    highGrams >= lowGrams;

  if (!usable) {
    return { lowUnits: 0, highUnits: 0, unavailable: true };
  }

  return {
    lowUnits: lowGrams / icrGramsPerUnit,
    highUnits: highGrams / icrGramsPerUnit,
    unavailable: false,
  };
};

/**
 * Formats the range for display. One decimal place, which is finer than any pen increment and so
 * cannot be read as a dialable figure, and the word "about" because it is an approximation of an
 * estimate.
 */
export const formatIllustrativeRange = (range: IllustrativeRange): string =>
  range.unavailable
    ? 'unavailable - check your carb ratio in settings'
    : `about ${range.lowUnits.toFixed(1)} to ${range.highUnits.toFixed(1)} U at your ratio`;
