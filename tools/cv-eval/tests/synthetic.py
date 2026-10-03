"""Builders for SYNTHETIC ground-truth CSVs. Not a fixture of real data - nothing here was weighed.

Shared by test_coverage_and_io.py and test_validate.py so the two suites cannot disagree about what a
valid row looks like.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from cv_eval.validate_ground_truth import GROUND_TRUTH_COLUMNS

#: A row that passes every rule, so a test can break exactly one thing and attribute the result.
VALID_ROW: dict[str, str] = {
    "meal_id": "M1",
    "dish_id": "khobz",
    "component_name": "khobz loaf",
    "grams_as_served": "100",
    "carbs_per_100g": "50",
    "composition_source": "TEST-TABLE",
    "composition_version": "v0",
    "photo_filename": "M1.jpg",
    "reference_object": "plate_24cm",
    "capture_height_cm": "40",
    "plate_state": "before_eating",
    "photo_quality": "good",
    "portion_fraction": "1.0",
    "plate_total_g": "100",
    "collected_at": "2026-10-03",
    "collector": "synthetic",
    "notes": "",
}


def row(**override: str) -> dict[str, str]:
    """A valid row with the given fields replaced."""
    unknown = set(override) - set(VALID_ROW)
    assert not unknown, f"not ground-truth columns: {sorted(unknown)}"
    return {**VALID_ROW, **override}


def csv_file(rows: list[dict[str, str]], directory: Path | None = None, name: str = "gt.csv") -> Path:
    """Write rows to a CSV and return its path.

    No quoting is applied, so no field may contain a comma. That is a limitation of the helper, not of
    the loader, and it keeps the fixtures readable.
    """
    for entry in rows:
        for column, value in entry.items():
            assert "," not in value, f"{column}={value!r} would need quoting"

    if directory is None:
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False, newline="", encoding="utf-8"
        )
        path = Path(handle.name)
        handle.close()
    else:
        path = directory / name

    with path.open("w", newline="", encoding="utf-8") as out:
        out.write(",".join(GROUND_TRUTH_COLUMNS) + "\n")
        for entry in rows:
            out.write(",".join(entry[column] for column in GROUND_TRUTH_COLUMNS) + "\n")
    return path
