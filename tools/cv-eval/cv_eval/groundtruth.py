"""Ground-truth and prediction CSV schemas, with validation that refuses rather than guesses.

ONE ROW PER WEIGHED COMPONENT, not per dish. The collection protocol weighs each component before
plating (docs/collection-protocol.md), so that is the unit the file records; a dish's true carbs are
the sum of its components. Recording only a dish total would discard the information that makes
hidden carbs visible - the 15 g of oil and the 20 g of sugar have to be rows of their own.

`photo_filename` is a REFERENCE ONLY. No image belongs in this repository.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

GROUND_TRUTH_COLUMNS = (
    "meal_id",
    "dish_id",
    "component_name",
    "grams_as_served",
    "carbs_per_100g",
    "composition_source",
    "composition_version",
    "photo_filename",
    "reference_object",
    "capture_height_cm",
    "plate_state",
    "photo_quality",
    "portion_fraction",
    "collected_at",
    "collector",
    "notes",
)

PREDICTION_COLUMNS = (
    "meal_id",
    "kind",
    "central_g",
    "low_g",
    "high_g",
    "confidence",
    "reason",
    "predictor_name",
    "predictor_version",
)

PLATE_STATES = ("before_eating", "partly_eaten")
PHOTO_QUALITIES = ("good", "dim", "oblique", "occluded", "blurry")
PREDICTION_KINDS = ("ESTIMATE", "LOW_CONFIDENCE", "UNRECOGNIZED")


class GroundTruthError(ValueError):
    """A row the harness refuses to score. Never silently skipped."""


@dataclass(frozen=True)
class Component:
    meal_id: str
    dish_id: str
    component_name: str
    grams_as_served: float
    carbs_per_100g: float
    composition_source: str
    composition_version: str
    photo_filename: str
    reference_object: str
    plate_state: str
    photo_quality: str
    portion_fraction: float

    @property
    def carbs_g(self) -> float:
        """Derived, never read from the file.

        Storing a carbs figure alongside its inputs invites the two to disagree; deriving it means
        the composition source and version are always the ones that produced the number.
        """
        return self.grams_as_served * self.carbs_per_100g / 100 * self.portion_fraction


@dataclass(frozen=True)
class GroundTruthMeal:
    meal_id: str
    dish_id: str
    components: list[Component]

    @property
    def true_carbs_g(self) -> float:
        return sum(c.carbs_g for c in self.components)

    @property
    def photo_filename(self) -> str:
        return self.components[0].photo_filename

    @property
    def photo_quality(self) -> str:
        return self.components[0].photo_quality

    @property
    def composition_sources(self) -> set[str]:
        return {f"{c.composition_source} {c.composition_version}".strip() for c in self.components}


@dataclass(frozen=True)
class Prediction:
    """What a predictor committed to for one meal. Mirrors the contract in docs/cv-plan.md section 2."""

    meal_id: str
    kind: str
    central_g: float | None
    low_g: float | None
    high_g: float | None
    confidence: float | None
    reason: str
    predictor_name: str
    predictor_version: str

    @property
    def is_estimate(self) -> bool:
        return self.kind == "ESTIMATE"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GroundTruthError(message)


def _float(row: dict[str, str], column: str, where: str, default: float | None = None) -> float:
    raw = (row.get(column) or "").strip()
    if raw == "" and default is not None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise GroundTruthError(f"{where}: {column}={raw!r} is not a number") from exc


def load_ground_truth(path: Path, known_dish_ids: set[str] | None = None) -> list[GroundTruthMeal]:
    """Load and validate. Raises on the first bad row - a half-validated dataset is worse than none."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = set(GROUND_TRUTH_COLUMNS) - set(reader.fieldnames or [])
        _require(not missing, f"{path.name}: missing columns {sorted(missing)}")
        rows = list(reader)

    _require(bool(rows), f"{path.name}: no data rows")

    components: list[Component] = []
    for index, row in enumerate(rows, start=2):  # start=2: row 1 is the header
        where = f"{path.name} line {index}"
        meal_id = (row["meal_id"] or "").strip()
        dish_id = (row["dish_id"] or "").strip()
        _require(bool(meal_id), f"{where}: meal_id is blank")
        _require(bool(dish_id), f"{where}: dish_id is blank")
        if known_dish_ids is not None:
            _require(
                dish_id in known_dish_ids,
                f"{where}: dish_id {dish_id!r} is not in the controlled list (data/dishes.csv)",
            )

        grams = _float(row, "grams_as_served", where)
        carbs_per_100g = _float(row, "carbs_per_100g", where)
        portion_fraction = _float(row, "portion_fraction", where, default=1.0)
        _require(grams > 0, f"{where}: grams_as_served must be > 0, got {grams}")
        _require(
            0 <= carbs_per_100g <= 100,
            f"{where}: carbs_per_100g must be 0-100, got {carbs_per_100g}",
        )
        _require(
            0 < portion_fraction <= 1,
            f"{where}: portion_fraction must be in (0, 1], got {portion_fraction}",
        )

        source = (row["composition_source"] or "").strip()
        _require(
            bool(source),
            f"{where}: composition_source is blank - a carb figure with no provenance is not ground truth",
        )
        _require(bool((row["photo_filename"] or "").strip()), f"{where}: photo_filename is blank")

        plate_state = (row["plate_state"] or "").strip()
        photo_quality = (row["photo_quality"] or "").strip()
        _require(plate_state in PLATE_STATES, f"{where}: plate_state must be one of {PLATE_STATES}")
        _require(
            photo_quality in PHOTO_QUALITIES,
            f"{where}: photo_quality must be one of {PHOTO_QUALITIES}",
        )

        components.append(
            Component(
                meal_id=meal_id,
                dish_id=dish_id,
                component_name=(row["component_name"] or "").strip(),
                grams_as_served=grams,
                carbs_per_100g=carbs_per_100g,
                composition_source=source,
                composition_version=(row["composition_version"] or "").strip(),
                photo_filename=(row["photo_filename"] or "").strip(),
                reference_object=(row["reference_object"] or "").strip(),
                plate_state=plate_state,
                photo_quality=photo_quality,
                portion_fraction=portion_fraction,
            )
        )

    grouped: dict[str, list[Component]] = {}
    for component in components:
        grouped.setdefault(component.meal_id, []).append(component)

    meals: list[GroundTruthMeal] = []
    for meal_id, group in grouped.items():
        dish_ids = {c.dish_id for c in group}
        _require(
            len(dish_ids) == 1,
            f"{path.name}: meal_id {meal_id!r} has conflicting dish_ids {sorted(dish_ids)}",
        )
        meals.append(GroundTruthMeal(meal_id=meal_id, dish_id=group[0].dish_id, components=group))
    return meals


def load_predictions(path: Path) -> list[Prediction]:
    """Load predictions from CSV, so a model in any language can be scored by this code."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = set(PREDICTION_COLUMNS) - set(reader.fieldnames or [])
        _require(not missing, f"{path.name}: missing columns {sorted(missing)}")
        rows = list(reader)

    predictions: list[Prediction] = []
    for index, row in enumerate(rows, start=2):
        where = f"{path.name} line {index}"
        kind = (row["kind"] or "").strip()
        _require(kind in PREDICTION_KINDS, f"{where}: kind must be one of {PREDICTION_KINDS}")

        if kind == "ESTIMATE":
            central = _float(row, "central_g", where)
            low = _float(row, "low_g", where)
            high = _float(row, "high_g", where)
            _require(low <= central <= high, f"{where}: need low <= central <= high, got {low}/{central}/{high}")
            _require(low >= 0, f"{where}: low_g must be >= 0, got {low}")
            confidence = _float(row, "confidence", where, default=0.0)
            _require(0 <= confidence <= 1, f"{where}: confidence must be 0-1, got {confidence}")
        else:
            # A non-estimate must not smuggle a number through; it routes to manual entry.
            central = low = high = confidence = None
            _require(
                bool((row["reason"] or "").strip()),
                f"{where}: {kind} needs a reason so the failure mode is attributable",
            )

        predictions.append(
            Prediction(
                meal_id=(row["meal_id"] or "").strip(),
                kind=kind,
                central_g=central,
                low_g=low,
                high_g=high,
                confidence=confidence,
                reason=(row["reason"] or "").strip(),
                predictor_name=(row["predictor_name"] or "").strip(),
                predictor_version=(row["predictor_version"] or "").strip(),
            )
        )
    return predictions


def load_dish_ids(path: Path) -> set[str]:
    with path.open(newline="", encoding="utf-8") as handle:
        return {(row["dish_id"] or "").strip() for row in csv.DictReader(handle)}
