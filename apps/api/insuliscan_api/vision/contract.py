"""The carbohydrate-estimate contract, transcribed from docs/cv-plan.md section 2.

A discriminated union, mirroring the dosing engine's own style so that "no answer" is representable
and a bare number never is. The shape is NOT invented here - it is specified in the plan, and this
module exists to enforce it rather than to design it.

## Why validation is strict to the point of rudeness

Everything in this file guards one boundary: a third-party model's output arriving at an application
that computes insulin doses. A model can return anything - a plausible-looking object with one field
renamed, a number with a decimal point in the wrong place, prose instead of JSON, or an estimate of
1200 g. None of that may become a dose.

So: `extra='forbid'`, bounds on every number, a closed reason enum, and a cross-field check that the
total matches the items. **Any failure becomes UNRECOGNIZED, which routes to manual entry** - the path
that worked before any of this existed. There is deliberately no "partially valid" outcome.

The engine never sees any of this. `SR-3` refuses carbohydrates that are not flagged as
human-confirmed, and the only number that reaches `calculateDose` is one the user typed.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Mirrors the engine's own carb ceiling (`CARBS_IMPLAUSIBLY_LARGE`, 400 g inclusive). A model that
#: returns more than a whole pizza is wrong, not informative.
MAX_CARBS_G = 400.0

#: Items whose summed central value may differ from the stated total by at most this, in grams.
#: Not zero: a model may round each item independently. Not loose either - a total that disagrees with
#: its own items by more than this is incoherent output, not rounding.
TOTAL_TOLERANCE_G = 1.0

#: Hard cap on how many items a photograph may be said to contain. A 50-item response is either a
#: malfunction or an attempt to make the review screen unusable, and per-item acknowledgement means
#: the user would have to tap 50 times.
MAX_ITEMS = 12


class CvReason(StrEnum):
    """Closed set, from cv-plan section 2 plus the two this implementation needs.

    A reason outside this set fails validation, because the app maps reasons to specific copy and an
    unknown one would render as a machine code to a user.
    """

    NO_FOOD_DETECTED = "NO_FOOD_DETECTED"
    TOO_DARK = "TOO_DARK"
    TOO_BLURRY = "TOO_BLURRY"
    PLATE_OBSCURED = "PLATE_OBSCURED"
    DISH_NOT_IN_CATALOGUE = "DISH_NOT_IN_CATALOGUE"
    CONFIDENCE_BELOW_THRESHOLD = "CONFIDENCE_BELOW_THRESHOLD"
    MULTIPLE_PLATES = "MULTIPLE_PLATES"
    #: Added here, not in cv-plan: the model answered but the answer did not satisfy this contract.
    #: Deliberately indistinguishable to the user from any other refusal - all of them mean "type it
    #: in yourself" - but distinguishable in the logs, because the two have very different causes.
    MODEL_OUTPUT_INVALID = "MODEL_OUTPUT_INVALID"
    #: The vision service could not be reached, timed out, or is not configured.
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"


class ItemBasis(StrEnum):
    """How the quantity was arrived at.

    Load-bearing per cv-plan: it separates "the model guessed the mass" from "the user counted the
    pieces". Without it the two are indistinguishable in the logs and an evaluation of the model is
    uninterpretable.
    """

    USER_COUNT = "user_count"
    USER_HOUSEHOLD_MEASURE = "user_household_measure"
    REFERENCE_OBJECT = "reference_object"
    MODEL_ESTIMATE = "model_estimate"


Grams = Annotated[float, Field(ge=0.0, le=MAX_CARBS_G)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
ShortText = Annotated[str, Field(min_length=1, max_length=120)]


class Strict(BaseModel):
    """Base for every model here: unknown fields are an error, not something to ignore.

    `extra='forbid'` is the single most valuable line in this file. A model that renames `centralG`
    to `centerG` would otherwise silently produce an item with a default central value.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


class CarbRange(Strict):
    low_g: Grams
    central_g: Grams
    high_g: Grams

    @model_validator(mode="after")
    def ordered(self) -> CarbRange:
        if not self.low_g <= self.central_g <= self.high_g:
            raise ValueError(
                f"need low <= central <= high, got {self.low_g}/{self.central_g}/{self.high_g}"
            )
        return self

    @property
    def width_g(self) -> float:
        return self.high_g - self.low_g


class CvItem(Strict):
    label: ShortText
    #: As the USER would express it ("2 rounds"), not as grams. The grams live in `carbs`.
    quantity: ShortText
    carbs: CarbRange
    confidence: Confidence
    basis: ItemBasis


class CvEstimate(Strict):
    kind: Literal["ESTIMATE"]
    items: Annotated[list[CvItem], Field(min_length=1, max_length=MAX_ITEMS)]
    total: CarbRange
    confidence: Confidence
    model_version: ShortText

    @model_validator(mode="after")
    def total_matches_items(self) -> CvEstimate:
        """The stated total must be the items' total.

        A model that lists three items and then asserts a total unrelated to them has produced
        incoherent output, and there is no safe way to pick which half to believe.
        """
        for field in ("low_g", "central_g", "high_g"):
            summed = sum(getattr(item.carbs, field) for item in self.items)
            stated = getattr(self.total, field)
            if abs(summed - stated) > TOTAL_TOLERANCE_G:
                raise ValueError(
                    f"total.{field} is {stated} but the items sum to {summed}"
                    f" (tolerance {TOTAL_TOLERANCE_G} g)"
                )
        return self


class CvLowConfidence(Strict):
    """The model recognised something but will not stand behind the number.

    Carries items so the review screen can still show what it thought it saw, clearly marked as not
    usable. Routes to manual entry exactly like UNRECOGNIZED.
    """

    kind: Literal["LOW_CONFIDENCE"]
    items: Annotated[list[CvItem], Field(max_length=MAX_ITEMS)] = []
    reason: CvReason
    model_version: ShortText


class CvUnrecognized(Strict):
    kind: Literal["UNRECOGNIZED"]
    reason: CvReason
    model_version: ShortText


CvResult = Annotated[
    CvEstimate | CvLowConfidence | CvUnrecognized,
    Field(discriminator="kind"),
]


def unrecognized(reason: CvReason, model_version: str = "unavailable") -> CvUnrecognized:
    """The single fallback used for every failure path, so they cannot diverge.

    Timeout, connection error, non-JSON body, schema violation, missing configuration: all of them
    end here. The user sees one behaviour - manual entry - and the log records which cause it was.
    """
    return CvUnrecognized(kind="UNRECOGNIZED", reason=reason, model_version=model_version)
