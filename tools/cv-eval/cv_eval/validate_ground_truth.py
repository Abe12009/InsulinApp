"""Check a ground-truth CSV against the schema and the collection protocol.

This module owns **every rule** about what a valid ground-truth file looks like, and it has two front
ends with deliberately different behaviour:

- `load_ground_truth` (in `groundtruth.py`) raises on the **first** error, because a half-validated
  dataset is worse than none on the scoring path.
- this module's CLI collects **every** problem with its line number, because the person who just spent
  a week weighing meals needs the whole list in one pass, not one error per run.

The rules live here once. Two copies would drift, and this repository would then hold two different
definitions of a valid ground-truth file.

## Errors versus warnings

An **error** means the file cannot be trusted as ground truth: a weight that is not a positive number,
a carb figure with no provenance, a dish outside the controlled list, weights that do not add up. The
CLI exits non-zero.

A **warning** means a human should look: implausible but not impossible. Warnings never fail the run,
because a validator that blocks on suspicion teaches people to bypass it.

What is deliberately **neither**: a `photo_quality` other than `good`. The protocol says keep the bad
photos - real users take bad photos, and an evaluation set of only good ones overstates accuracy.
There is a test asserting this stays silent.

## What this cannot check

Nothing here can tell whether the weights are **true**. A clean report means the file is internally
consistent and schema-conformant; it does not mean anybody weighed anything correctly. The plate-total
cross-check is the only arithmetic check on the collector's honesty, and it only works when every
component on the plate has a row.
"""

from __future__ import annotations

import argparse
import csv
import sys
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
    "plate_total_g",
    "collected_at",
    "collector",
    "notes",
)

PLATE_STATES = ("before_eating", "partly_eaten")
PHOTO_QUALITIES = ("good", "dim", "oblique", "occluded", "blurry")

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"

# --------------------------------------------------------------------------------------
# Thresholds. Every number below was invented by an engineer so the code could run.
# None of them is a clinical, statistical or nutritional claim. See README.md.
# --------------------------------------------------------------------------------------

#: Plate total may differ from the sum of component weights by the LARGER of these two: a flat
#: allowance for scale resolution and crumbs left in the pan, and a proportion for the fact that a
#: 2 kg couscous loses more in transfer than a 120 g loaf.
#:
#: PLACEHOLDER, both of them. The right values come from the scale actually used and from measuring
#: how much a plating step really loses, which nobody has done. Flagged for whoever owns the protocol.
PLATE_TOTAL_TOLERANCE_G = 5.0
PLATE_TOTAL_TOLERANCE_FRACTION = 0.02

#: Above this a plate is suspicious rather than impossible - a family dish photographed whole, or a
#: weight entered in the wrong unit. PLACEHOLDER: a dietitian should set it per dish, not globally.
PLATE_MAX_PLAUSIBLE_G = 1500.0

#: Above this a single weighed component is suspicious. PLACEHOLDER, same caveat.
COMPONENT_MAX_PLAUSIBLE_G = 1000.0

#: Only near-pure sugar, flour or starch reaches this. Above 100 is impossible and is an ERROR; this
#: band is the warning just below it. PLACEHOLDER: a dietitian should confirm the band.
CARBS_PER_100G_SUSPICIOUS = 95.0

#: A single meal above this is worth a second look. PLACEHOLDER - and note the engine's own large-carb
#: guard is a separate, independently set number; these two must not be confused.
MEAL_MAX_PLAUSIBLE_CARBS_G = 250.0

#: Plausible range for the camera height the protocol asks for, in cm. PLACEHOLDER.
CAPTURE_HEIGHT_PLAUSIBLE_CM = (20.0, 80.0)

#: A composition source containing this is not a real food composition table.
SYNTHETIC_SOURCE_MARKER = "SYNTHETIC"


@dataclass(frozen=True)
class Problem:
    """One thing wrong with the file.

    `code` is stable and is what tests assert on; `message` is for humans and free to be reworded.
    `lines` are FILE lines, so the header is line 1 and the first data row is line 2 - the numbers a
    spreadsheet or a text editor shows.
    """

    severity: str
    lines: tuple[int, ...]
    code: str
    message: str

    @property
    def is_error(self) -> bool:
        return self.severity == SEVERITY_ERROR

    def describe(self, source: str | None = None) -> str:
        """`source` strips the "<file> line 7: " prefix, which the line column already shows.

        The prefix stays in `message` because `load_ground_truth` raises that string on its own, where
        naming the file and line is the only context the reader gets.
        """
        message = self.message
        if source is not None and message.startswith(source):
            _, _, rest = message.partition(": ")
            message = rest or message
        return f"{_format_lines(self.lines):<12} {self.severity.upper():<8} {self.code:<30} {message}"


@dataclass(frozen=True)
class ValidationReport:
    source: str
    rows: int
    meals: int
    #: In CHECK order (row by row, then per meal, then across the file), NOT sorted for display.
    #: `load_ground_truth` depends on this: the first error here is the one it raises, which keeps its
    #: behaviour identical to before the rules moved into this module.
    problems: tuple[Problem, ...]
    dishes_source: str
    photos_source: str
    tolerance_g: float
    tolerance_fraction: float

    @property
    def errors(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if p.is_error)

    @property
    def warnings(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if not p.is_error)

    @property
    def ok(self) -> bool:
        """True when nothing is an error. Warnings do not make a file unusable."""
        return not self.errors

    def render(self) -> str:
        lines = [
            f"{self.source}: {self.rows} data rows, {self.meals} meals",
            f"  dish list: {self.dishes_source}",
            f"  photos:    {self.photos_source}",
            f"  plate-total tolerance: the larger of {self.tolerance_g:g} g and "
            f"{self.tolerance_fraction * 100:g} % of the component sum",
            "  (both tolerance figures are PLACEHOLDERS - see cv_eval/validate_ground_truth.py)",
            "",
        ]
        if not self.problems:
            lines += [
                "No problems found.",
                "",
                "That means the file is internally consistent and conforms to the schema. It does NOT",
                "mean the weights are correct - no validator can check that.",
            ]
            return "\n".join(lines) + "\n"

        # Sorted for reading. `self.problems` keeps check order for the loader.
        for problem in sorted(self.problems, key=lambda p: (p.lines or (0,), p.code)):
            lines.append(f"  {problem.describe(self.source)}")

        lines += ["", f"{len(self.errors)} errors, {len(self.warnings)} warnings"]
        if self.errors:
            lines.append("ERRORS PRESENT - this file is not usable as ground truth.")
        else:
            lines.append("No errors. The warnings above are for a human to review, not blockers.")
        return "\n".join(lines) + "\n"


def _format_lines(lines: tuple[int, ...]) -> str:
    if not lines:
        return "file"
    if len(lines) == 1:
        return f"line {lines[0]}"
    if tuple(range(lines[0], lines[-1] + 1)) == lines:
        return f"lines {lines[0]}-{lines[-1]}"
    return "lines " + ",".join(str(n) for n in lines)


# --------------------------------------------------------------------------------------
# Row parsing
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    """One CSV row, trimmed and numerically parsed. A `None` number failed to parse."""

    line: int
    meal_id: str
    dish_id: str
    component_name: str
    grams: float | None
    carbs_per_100g: float | None
    portion_fraction: float | None
    plate_total_g: float | None
    capture_height_cm: float | None
    composition_source: str
    composition_version: str
    photo_filename: str
    plate_state: str
    photo_quality: str

    @property
    def carbs_g(self) -> float | None:
        if self.grams is None or self.carbs_per_100g is None or self.portion_fraction is None:
            return None
        return self.grams * self.carbs_per_100g / 100 * self.portion_fraction


def _parse_float(
    raw: str,
    column: str,
    where: str,
    line: int,
    blank_default: float | None = None,
    blank_ok: bool = False,
) -> tuple[float | None, Problem | None]:
    """Returns (value, problem).

    Three ways a blank is treated, which is why this is not a one-liner: `blank_ok` means the column is
    optional and a blank yields `None` with no complaint; `blank_default` means a blank stands for a
    stated value; neither means a blank is as wrong as "abc".

    The message wording is load-bearing: `load_ground_truth` raises it verbatim and its tests pin it.
    """
    if raw == "":
        if blank_ok:
            return None, None
        if blank_default is not None:
            return blank_default, None
    try:
        return float(raw), None
    except ValueError:
        return None, Problem(
            SEVERITY_ERROR,
            (line,),
            f"{column.upper()}_NOT_A_NUMBER",
            f"{where}: {column}={raw!r} is not a number",
        )


def _row_problems(row: _Row, where: str, known_dish_ids: set[str] | None) -> list[Problem]:
    """Per-row rules, in the order `load_ground_truth` used to check them.

    The order is not cosmetic: the loader raises `problems[0]`, and the existing tests pin which
    message a row with several faults produces.
    """
    at = (row.line,)
    out: list[Problem] = []

    def error(code: str, message: str) -> None:
        out.append(Problem(SEVERITY_ERROR, at, code, f"{where}: {message}"))

    def warn(code: str, message: str) -> None:
        out.append(Problem(SEVERITY_WARNING, at, code, f"{where}: {message}"))

    if not row.meal_id:
        error("MEAL_ID_BLANK", "meal_id is blank")
    if not row.dish_id:
        error("DISH_ID_BLANK", "dish_id is blank")
    elif known_dish_ids is not None and row.dish_id not in known_dish_ids:
        error(
            "DISH_NOT_IN_LIST",
            f"dish_id {row.dish_id!r} is not in the controlled list (data/dishes.csv)",
        )

    # Numeric parse errors come before range checks, because that is the order the loader's three
    # `_float` calls used to run in.
    if row.grams is not None and row.grams <= 0:
        error("GRAMS_NOT_POSITIVE", f"grams_as_served must be > 0, got {row.grams}")
    if row.carbs_per_100g is not None and not 0 <= row.carbs_per_100g <= 100:
        error("CARBS_OUT_OF_RANGE", f"carbs_per_100g must be 0-100, got {row.carbs_per_100g}")
    if row.portion_fraction is not None and not 0 < row.portion_fraction <= 1:
        error(
            "PORTION_FRACTION_OUT_OF_RANGE",
            f"portion_fraction must be in (0, 1], got {row.portion_fraction}",
        )

    if not row.component_name:
        error(
            "COMPONENT_NAME_BLANK",
            "component_name is blank - a weighed row that does not say what was weighed cannot be audited",
        )
    if not row.composition_source:
        error(
            "COMPOSITION_SOURCE_BLANK",
            "composition_source is blank - a carb figure with no provenance is not ground truth",
        )
    if not row.composition_version:
        error(
            "COMPOSITION_VERSION_BLANK",
            "composition_version is blank - tables are revised, so the version is part of the provenance",
        )
    if not row.photo_filename:
        error("PHOTO_FILENAME_BLANK", "photo_filename is blank")
    if row.plate_state not in PLATE_STATES:
        error("PLATE_STATE_INVALID", f"plate_state must be one of {PLATE_STATES}")
    if row.photo_quality not in PHOTO_QUALITIES:
        error("PHOTO_QUALITY_INVALID", f"photo_quality must be one of {PHOTO_QUALITIES}")

    if row.plate_total_g is not None and row.plate_total_g <= 0:
        error("PLATE_TOTAL_NOT_POSITIVE", f"plate_total_g must be > 0, got {row.plate_total_g}")

    # Plausibility. Warnings only - implausible is not impossible.
    if row.grams is not None and row.grams > COMPONENT_MAX_PLAUSIBLE_G:
        warn(
            "COMPONENT_IMPLAUSIBLY_HEAVY",
            f"grams_as_served {row.grams:g} g is above {COMPONENT_MAX_PLAUSIBLE_G:g} g for one component",
        )
    if (
        row.carbs_per_100g is not None
        and CARBS_PER_100G_SUSPICIOUS < row.carbs_per_100g <= 100
    ):
        warn(
            "CARBS_IMPLAUSIBLY_HIGH",
            f"carbs_per_100g {row.carbs_per_100g:g} is above {CARBS_PER_100G_SUSPICIOUS:g} - "
            "only near-pure sugar, flour or starch reaches that",
        )
    if row.capture_height_cm is None:
        warn("CAPTURE_HEIGHT_NOT_RECORDED", "capture_height_cm is blank or unparsable")
    else:
        low, high = CAPTURE_HEIGHT_PLAUSIBLE_CM
        if not low <= row.capture_height_cm <= high:
            warn(
                "CAPTURE_HEIGHT_IMPLAUSIBLE",
                f"capture_height_cm {row.capture_height_cm:g} is outside {low:g}-{high:g} cm",
            )
    return out


# --------------------------------------------------------------------------------------
# Meal-level and file-level rules
# --------------------------------------------------------------------------------------


def _meal_problems(
    source: str,
    meal_id: str,
    rows: list[_Row],
    tolerance_g: float,
    tolerance_fraction: float,
) -> list[Problem]:
    at = tuple(r.line for r in rows)
    out: list[Problem] = []

    dish_ids = {r.dish_id for r in rows if r.dish_id}
    if len(dish_ids) > 1:
        out.append(
            Problem(
                SEVERITY_ERROR,
                at,
                "MEAL_DISH_CONFLICT",
                f"{source}: meal_id {meal_id!r} has conflicting dish_ids {sorted(dish_ids)}",
            )
        )

    stated = [r.plate_total_g for r in rows if r.plate_total_g is not None]
    totals = {t for t in stated if t > 0}
    if stated and not totals:
        # The row rule already reported the non-positive weight. Adding "no plate total recorded" on
        # top would be a second complaint about one mistake.
        return out
    if len(totals) > 1:
        out.append(
            Problem(
                SEVERITY_ERROR,
                at,
                "PLATE_TOTAL_CONFLICT",
                f"{source}: meal_id {meal_id!r} states more than one plate_total_g: "
                f"{sorted(totals)}",
            )
        )
        return out

    weights = [r.grams for r in rows if r.grams is not None and r.grams > 0]
    component_sum = sum(weights)

    if not totals:
        out.append(
            Problem(
                SEVERITY_WARNING,
                at,
                "PLATE_TOTAL_NOT_RECORDED",
                f"{source}: meal_id {meal_id!r} records no plate_total_g, so the components "
                f"({component_sum:g} g) are not cross-checked against anything",
            )
        )
    else:
        plate_total = totals.pop()
        # The larger of the two allowances. The flat term covers scale resolution on a small plate;
        # the proportional term covers a 2 kg dish, where 5 g would be absurdly strict.
        allowed = max(tolerance_g, tolerance_fraction * component_sum)
        if abs(plate_total - component_sum) > allowed:
            out.append(
                Problem(
                    SEVERITY_ERROR,
                    at,
                    "PLATE_TOTAL_MISMATCH",
                    f"{source}: meal_id {meal_id!r} plate_total_g {plate_total:g} g vs components "
                    f"{component_sum:g} g, off by {abs(plate_total - component_sum):g} g "
                    f"(allowed {allowed:g} g). Either a weight is wrong, or a component on the "
                    f"plate has no row - in which case leave plate_total_g blank",
                )
            )
        if plate_total > PLATE_MAX_PLAUSIBLE_G:
            out.append(
                Problem(
                    SEVERITY_WARNING,
                    at,
                    "PLATE_IMPLAUSIBLY_HEAVY",
                    f"{source}: meal_id {meal_id!r} plate_total_g {plate_total:g} g is above "
                    f"{PLATE_MAX_PLAUSIBLE_G:g} g",
                )
            )

    meal_carbs = sum(r.carbs_g for r in rows if r.carbs_g is not None)
    if meal_carbs > MEAL_MAX_PLAUSIBLE_CARBS_G:
        out.append(
            Problem(
                SEVERITY_WARNING,
                at,
                "MEAL_CARBS_IMPLAUSIBLE",
                f"{source}: meal_id {meal_id!r} derives {meal_carbs:.1f} g of carbohydrate, above "
                f"{MEAL_MAX_PLAUSIBLE_CARBS_G:g} g for one meal",
            )
        )

    seen: dict[str, int] = {}
    for row in rows:
        if row.component_name and row.component_name in seen:
            out.append(
                Problem(
                    SEVERITY_WARNING,
                    (seen[row.component_name], row.line),
                    "DUPLICATE_COMPONENT_NAME",
                    f"{source}: meal_id {meal_id!r} lists {row.component_name!r} twice - deliberate, "
                    f"or a copy-pasted row?",
                )
            )
        elif row.component_name:
            seen[row.component_name] = row.line
    return out


def _synthetic_source_problems(source: str, rows: list[_Row]) -> list[Problem]:
    """One warning per fake composition table, not one per row.

    Grouped deliberately: the same warning repeated on every row of the file is noise, and noise is how
    a report trains people to stop reading it.
    """
    by_table: dict[str, list[int]] = {}
    for row in rows:
        if SYNTHETIC_SOURCE_MARKER in row.composition_source.upper():
            by_table.setdefault(row.composition_source, []).append(row.line)

    return [
        Problem(
            SEVERITY_WARNING,
            tuple(lines),
            "SYNTHETIC_SOURCE",
            f"{source}: composition_source {table!r} on {len(lines)} rows is not a real composition "
            f"table, so nothing scored from this file is real ground truth",
        )
        for table, lines in sorted(by_table.items())
    ]


def _photo_problems(source: str, rows: list[_Row], photos_dir: Path | None) -> list[Problem]:
    """One filename belongs to exactly one meal, and the file has to be there.

    Every component row of one meal shares one filename - that is correct and must not be flagged.
    The rule is one filename to one `meal_id`; a filename reaching two meals is a copy-paste error
    that would silently score one photo twice.
    """
    out: list[Problem] = []

    owners: dict[str, dict[str, list[int]]] = {}
    for row in rows:
        if row.photo_filename:
            owners.setdefault(row.photo_filename, {}).setdefault(row.meal_id, []).append(row.line)

    for filename, by_meal in owners.items():
        if len(by_meal) > 1:
            lines = tuple(sorted(line for lines in by_meal.values() for line in lines))
            out.append(
                Problem(
                    SEVERITY_ERROR,
                    lines,
                    "PHOTO_SHARED_BY_MEALS",
                    f"{source}: photo {filename!r} is claimed by more than one meal "
                    f"({sorted(by_meal)}) - one photo is one meal",
                )
            )

    if photos_dir is None:
        return out

    # Matched against a LISTING with an exact string compare, not Path.exists(): on Windows
    # exists() is case-insensitive and on Linux it is not, so a CSV naming SYNTH-001.JPG for a file
    # called SYNTH-001.jpg would pass on a developer's machine and fail in CI.
    present = {path.name for path in photos_dir.iterdir() if path.is_file()}
    lowered = {name.lower(): name for name in present}
    for filename, by_meal in sorted(owners.items()):
        if filename in present:
            continue
        lines = tuple(sorted(line for lines in by_meal.values() for line in lines))
        actual = lowered.get(filename.lower())
        if actual is not None:
            out.append(
                Problem(
                    SEVERITY_ERROR,
                    lines,
                    "PHOTO_CASE_MISMATCH",
                    f"{source}: photo {filename!r} is not in {photos_dir}, but {actual!r} is - "
                    f"a case-only difference, which passes on Windows and fails on Linux",
                )
            )
        else:
            out.append(
                Problem(
                    SEVERITY_ERROR,
                    lines,
                    "PHOTO_MISSING",
                    f"{source}: photo {filename!r} is not in {photos_dir}",
                )
            )
    return out


# --------------------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------------------


class StructuralError(ValueError):
    """The file cannot be read as a ground-truth CSV at all, so no row can be checked."""


def read_rows(path: Path) -> list[dict[str, str]]:
    """Raises StructuralError when the file is unusable - no point reporting rows of nonsense."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = set(GROUND_TRUTH_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise StructuralError(f"{path.name}: missing columns {sorted(missing)}")
        rows = list(reader)
    if not rows:
        raise StructuralError(f"{path.name}: no data rows")
    return rows


def validate_rows(
    rows: list[dict[str, str]],
    source: str,
    known_dish_ids: set[str] | None = None,
    photos_dir: Path | None = None,
    tolerance_g: float = PLATE_TOTAL_TOLERANCE_G,
    tolerance_fraction: float = PLATE_TOTAL_TOLERANCE_FRACTION,
) -> ValidationReport:
    """Every rule, over already-read rows. Collects; never raises on a data problem."""
    problems: list[Problem] = []
    parsed: list[_Row] = []

    for index, raw in enumerate(rows, start=2):  # start=2: the header is line 1
        where = f"{source} line {index}"

        def get(column: str, _raw: dict[str, str] = raw) -> str:
            return (_raw.get(column) or "").strip()

        grams, grams_problem = _parse_float(get("grams_as_served"), "grams_as_served", where, index)
        carbs, carbs_problem = _parse_float(get("carbs_per_100g"), "carbs_per_100g", where, index)
        fraction, fraction_problem = _parse_float(
            get("portion_fraction"), "portion_fraction", where, index, blank_default=1.0
        )
        # Optional column: blank means "not weighed", which is a warning later, not a parse error.
        # A literal 0 must still reach the row rules as a value, so it can be refused as a weight.
        total, total_problem = _parse_float(
            get("plate_total_g"), "plate_total_g", where, index, blank_ok=True
        )
        # A missing or unparsable capture height is metadata, not truth, so it warns rather than errors
        # - the parse problem is deliberately dropped and `None` becomes CAPTURE_HEIGHT_NOT_RECORDED.
        height, _ = _parse_float(
            get("capture_height_cm"), "capture_height_cm", where, index, blank_ok=True
        )

        row = _Row(
            line=index,
            meal_id=get("meal_id"),
            dish_id=get("dish_id"),
            component_name=get("component_name"),
            grams=grams,
            carbs_per_100g=carbs,
            portion_fraction=fraction,
            plate_total_g=total,
            capture_height_cm=height,
            composition_source=get("composition_source"),
            composition_version=get("composition_version"),
            photo_filename=get("photo_filename"),
            plate_state=get("plate_state"),
            photo_quality=get("photo_quality"),
        )
        parsed.append(row)

        # Parse failures first, in the loader's original field order.
        problems.extend(
            p for p in (grams_problem, carbs_problem, fraction_problem, total_problem) if p
        )
        problems.extend(_row_problems(row, where, known_dish_ids))

    by_meal: dict[str, list[_Row]] = {}
    for row in parsed:
        by_meal.setdefault(row.meal_id, []).append(row)
    for meal_id, meal_rows in by_meal.items():
        problems.extend(
            _meal_problems(source, meal_id, meal_rows, tolerance_g, tolerance_fraction)
        )

    problems.extend(_synthetic_source_problems(source, parsed))
    problems.extend(_photo_problems(source, parsed, photos_dir))

    return ValidationReport(
        source=source,
        rows=len(parsed),
        meals=len(by_meal),
        problems=tuple(problems),
        dishes_source=(
            "(not given - dish_id values are NOT checked)"
            if known_dish_ids is None
            else f"{len(known_dish_ids)} dishes"
        ),
        photos_source=(
            "(not given - photo files are NOT checked)" if photos_dir is None else str(photos_dir)
        ),
        tolerance_g=tolerance_g,
        tolerance_fraction=tolerance_fraction,
    )


def validate_ground_truth(
    path: Path,
    known_dish_ids: set[str] | None = None,
    photos_dir: Path | None = None,
    tolerance_g: float = PLATE_TOTAL_TOLERANCE_G,
    tolerance_fraction: float = PLATE_TOTAL_TOLERANCE_FRACTION,
) -> ValidationReport:
    """Read and check a file. Raises StructuralError only when the file is unreadable as a CSV."""
    return validate_rows(
        read_rows(path),
        source=path.name,
        known_dish_ids=known_dish_ids,
        photos_dir=photos_dir,
        tolerance_g=tolerance_g,
        tolerance_fraction=tolerance_fraction,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cv_eval.validate_ground_truth",
        description=(
            "Check a ground-truth CSV against the schema and the collection protocol. Reports every "
            "problem with its line number. Exits 1 if any problem is an error. Reads no image files."
        ),
    )
    parser.add_argument("--ground-truth", required=True, type=Path, help="component-level CSV")
    parser.add_argument(
        "--dishes",
        type=Path,
        help="controlled dish list (default: the bundled data/dishes.csv)",
    )
    parser.add_argument(
        "--photos",
        type=Path,
        help="folder the photo filenames must exist in; omit to skip that check",
    )
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    parser.add_argument(
        "--plate-tolerance-g",
        type=float,
        default=PLATE_TOTAL_TOLERANCE_G,
        help=f"flat plate-total allowance in grams (default {PLATE_TOTAL_TOLERANCE_G:g}, a placeholder)",
    )
    parser.add_argument(
        "--plate-tolerance-percent",
        type=float,
        default=PLATE_TOTAL_TOLERANCE_FRACTION * 100,
        help=(
            f"proportional plate-total allowance, whichever is larger "
            f"(default {PLATE_TOTAL_TOLERANCE_FRACTION * 100:g} %%, a placeholder)"
        ),
    )
    args = parser.parse_args(argv)

    from .groundtruth import load_dish_ids  # local: avoids an import cycle at module load

    dishes = args.dishes if args.dishes is not None else Path(__file__).parent.parent / "data" / "dishes.csv"
    if not dishes.exists():
        print(f"dish list not found: {dishes}", file=sys.stderr)
        return 1

    if args.photos is not None and not args.photos.is_dir():
        print(f"photo folder not found: {args.photos}", file=sys.stderr)
        return 1

    try:
        report = validate_ground_truth(
            args.ground_truth,
            known_dish_ids=load_dish_ids(dishes),
            photos_dir=args.photos,
            tolerance_g=args.plate_tolerance_g,
            tolerance_fraction=args.plate_tolerance_percent / 100,
        )
    except StructuralError as exc:
        print(f"{exc}", file=sys.stderr)
        return 1

    rendered = report.render()
    if args.out:
        args.out.write_text(rendered, encoding="utf-8")
        print(f"wrote {args.out}")
        print(f"{len(report.errors)} errors, {len(report.warnings)} warnings")
    else:
        print(rendered, end="")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
