"""The interface anything scored by this harness must satisfy.

Two routes in, deliberately:

1. **In-process**: implement the `Predictor` protocol. Suits a Python baseline.
2. **Predictions CSV**: produce the columns in `groundtruth.PREDICTION_COLUMNS`. Suits a model in
   another language, or an API whose output was captured offline.

`MealContext` carries ONLY what a predictor could legitimately see at inference time. It does not
carry the ground truth, so a predictor cannot accidentally - or conveniently - read the answer.

NO BASELINE IS IMPLEMENTED HERE. The "structured picker with household portions" baseline from
docs/cv-plan.md needs a licensed food composition table, which this project does not have (cv-plan
section 3: the Moroccan tables exist but are paywalled with unknown commercial terms). Shipping a
stub would put something in the repository that looks like a baseline and is not one. The synthetic
predictors used to test the metrics live in tests/, where nobody will mistake them for a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .groundtruth import GroundTruthMeal, Prediction


@dataclass(frozen=True)
class MealContext:
    """Everything a predictor may see. Ground truth is absent by construction."""

    meal_id: str
    dish_id: str
    photo_filename: str
    reference_object: str
    photo_quality: str

    @classmethod
    def from_ground_truth(cls, meal: GroundTruthMeal) -> MealContext:
        """Strip a ground-truth meal down to what is observable.

        `dish_id` is included because the hybrid approach has the user confirm the dish, so a
        predictor scoring portions legitimately knows it. A pure image-only predictor should ignore
        this field - that is a property of the predictor, not of the harness.
        """
        return cls(
            meal_id=meal.meal_id,
            dish_id=meal.dish_id,
            photo_filename=meal.photo_filename,
            reference_object=meal.components[0].reference_object,
            photo_quality=meal.photo_quality,
        )


@runtime_checkable
class Predictor(Protocol):
    """Anything that turns an observable meal into an estimate, or declines to."""

    name: str
    version: str

    def predict(self, meal: MealContext) -> Prediction:
        """Return an ESTIMATE, or a LOW_CONFIDENCE / UNRECOGNIZED prediction with a reason.

        Declining is a first-class answer: the app falls back to manual entry, and the harness counts
        the abstention rather than scoring it as an error.
        """
        ...


def run_predictor(predictor: Predictor, meals: list[GroundTruthMeal]) -> list[Prediction]:
    """Score an in-process predictor over a ground-truth set."""
    return [predictor.predict(MealContext.from_ground_truth(meal)) for meal in meals]
