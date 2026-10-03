"""Ground-truth and prediction CSV loading, and the typed objects the scorer works with.

ONE ROW PER WEIGHED COMPONENT, not per dish. The collection protocol weighs each component before
plating (docs/collection-protocol.md), so that is the unit the file records; a dish's true carbs are
the sum of its components. Recording only a dish total would discard the information that makes
hidden carbs visible - the 15 g of oil and the 20 g of sugar have to be rows of their own.

`photo_filename` is a REFERENCE ONLY. No image belongs in this repository.

**The rules are not here.** Every rule about what makes a ground-truth row valid lives in
`validate_ground_truth.py`, which this module calls. One definition, two behaviours: `load_ground_truth`
raises on the FIRST error because a half-validated dataset is worse than none on the scoring path,
while the validator CLI reports every problem at once for the person fixing the file. Duplicating the
rules would give this repository two different definitions of a valid file.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .validate_ground_truth import (
    GROUND_TRUTH_COLUMNS,
    PHOTO_QUALITIES,
    PLATE_STATES,
    StructuralError,
    read_rows,
    validate_rows,
)

__all__ = [
    "GROUND_TRUTH_COLUMNS",
    "PREDICTION_COLUMNS",
    "PLATE_STATES",
    "PHOTO_QUALITIES",
    "PREDICTION_KINDS",
    "Component",
    "GroundTruthError",
    "GroundTruthMeal",
    "Prediction",
    "load_dish_ids",
    "load_ground_truth",
    "load_predictions",
]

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
    """Load and validate. Raises on the first bad row - a half-validated dataset is worse than none.

    Validation is delegated to `validate_ground_truth.validate_rows`, which returns its problems in
    check order, so the error raised here is the same one this function raised when it owned the rules
    itself. Warnings are ignored: implausible-but-possible is the validator CLI's business, not a
    reason to refuse to score.

    The photo-folder and plate-total-provenance checks are not applied here - this function has no
    photo folder to check against.
    """
    try:
        rows = read_rows(path)
    except StructuralError as exc:
        raise GroundTruthError(str(exc)) from exc

    report = validate_rows(rows, source=path.name, known_dish_ids=known_dish_ids)
    if report.errors:
        raise GroundTruthError(report.errors[0].message)

    # Every field below is known-good, which is why this is a plain parse with no checks in it. Any
    # guard added here would be a second definition of a valid row.
    components = [
        Component(
            meal_id=(row["meal_id"] or "").strip(),
            dish_id=(row["dish_id"] or "").strip(),
            component_name=(row["component_name"] or "").strip(),
            grams_as_served=float(row["grams_as_served"]),
            carbs_per_100g=float(row["carbs_per_100g"]),
            composition_source=(row["composition_source"] or "").strip(),
            composition_version=(row["composition_version"] or "").strip(),
            photo_filename=(row["photo_filename"] or "").strip(),
            reference_object=(row["reference_object"] or "").strip(),
            plate_state=(row["plate_state"] or "").strip(),
            photo_quality=(row["photo_quality"] or "").strip(),
            portion_fraction=float((row["portion_fraction"] or "").strip() or 1.0),
        )
        for row in rows
    ]

    grouped: dict[str, list[Component]] = {}
    for component in components:
        grouped.setdefault(component.meal_id, []).append(component)
    return [
        GroundTruthMeal(meal_id=meal_id, dish_id=group[0].dish_id, components=group)
        for meal_id, group in grouped.items()
    ]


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
