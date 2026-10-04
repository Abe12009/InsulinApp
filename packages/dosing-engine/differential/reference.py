"""An independent reference implementation of the InsuliScan dosing rules.

TRANSCRIBED FROM README.md - the formula block, the gate-order table, the plausibility-bounds
table and the warnings table - deliberately without consulting src/*.ts. The point is to express
the same specification a second time, in another language, and see whether the two agree.

HONEST LIMITATION: the same author wrote the README and the TypeScript, so this is not an
independent *understanding*. It can catch transcription slips, operation-order differences, float
handling and gate-order mistakes. It cannot catch a misreading of the clinical intent made
consistently in both places. See the note in README.md.

Standard library only. Run:

    python reference.py --out cases.json [--count 5000] [--seed 20261003]
"""

from __future__ import annotations

import argparse
import json
import math
import random
from typing import Any

# --- constants, from the README ------------------------------------------------------------

HYPO_THRESHOLD_MGDL = 70
MAX_READING_AGE_MINUTES = 15
SOFT_CAP_UNITS = 15
DEFAULT_IOB_DURATION_MINUTES = 240
EPSILON = 1e-9
MS_PER_MINUTE = 60_000

# "Plausibility bounds" table
CARBS_RANGE = (0.0, 400.0)
GLUCOSE_RANGE = (20.0, 600.0)
ICR_RANGE = (1.0, 150.0)
ISF_RANGE = (5.0, 300.0)
TARGET_RANGE = (70.0, 180.0)
ACTIVITY_RANGE = (0.0, 50.0)
IOB_DURATION_RANGE = (180.0, 300.0)

# "IOB curve": knee at 50% of duration, 65% of the dose still active there
IOB_KNEE_FRACTION = 0.5
IOB_REMAINING_AT_KNEE = 0.65

NUMERIC_FIELDS = (
    "carbsGrams",
    "currentGlucose",
    "glucoseTimestamp",
    "now",
    "icr",
    "isf",
    "targetGlucose",
    "penIncrement",
)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _in_range(value: float, low: float, high: float) -> bool:
    return low <= value <= high


def _refused(reason: str) -> dict[str, Any]:
    return {"kind": "REFUSED", "reason": reason}


# --- the IOB curve ------------------------------------------------------------------------


def bilinear_remaining(elapsed_minutes: float, duration_minutes: float) -> float:
    """remaining(t) from the README, clamped to [0, 1]."""
    knee = duration_minutes * IOB_KNEE_FRACTION
    if elapsed_minutes <= knee:
        remaining = 1 - (1 - IOB_REMAINING_AT_KNEE) * (elapsed_minutes / knee)
    else:
        remaining = IOB_REMAINING_AT_KNEE * (
            1 - (elapsed_minutes - knee) / (duration_minutes - knee)
        )
    return min(1.0, max(0.0, remaining))


def bilinear_iob(events: list[dict[str, float]], now: float, duration_minutes: float) -> float:
    total = 0.0
    for event in events:
        elapsed_minutes = (now - event["startedAt"]) / MS_PER_MINUTE
        total += event["units"] * bilinear_remaining(elapsed_minutes, duration_minutes)
    return total


def round_to_increment(dose: float, increment: float) -> float:
    """Normal rounding, except an EXACT TIE ROUNDS DOWN (README: 'exact ties round DOWN')."""
    steps = dose / increment
    floor_steps = math.floor(steps)
    fraction = steps - floor_steps
    chosen = floor_steps + 1 if fraction - 0.5 > EPSILON else floor_steps
    return chosen * increment


# --- the calculation ----------------------------------------------------------------------


def calculate_dose(inp: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or {}

    # Gate 1: implausible input. Order within this gate follows the bounds table.
    for field in NUMERIC_FIELDS:
        if not _finite(inp.get(field)):
            return _refused("NON_FINITE_INPUT")

    activity = inp.get("activityReductionPercent")
    activity = 0.0 if activity is None else activity
    if not _finite(activity):
        return _refused("NON_FINITE_INPUT")

    if inp["carbsGrams"] < CARBS_RANGE[0]:
        return _refused("CARBS_NEGATIVE")
    if inp["carbsGrams"] > CARBS_RANGE[1]:
        return _refused("CARBS_IMPLAUSIBLY_LARGE")
    if not _in_range(inp["currentGlucose"], *GLUCOSE_RANGE):
        return _refused("GLUCOSE_OUT_OF_RANGE")
    if not _in_range(inp["icr"], *ICR_RANGE):
        return _refused("ICR_OUT_OF_RANGE")
    if not _in_range(inp["isf"], *ISF_RANGE):
        return _refused("ISF_OUT_OF_RANGE")
    if not _in_range(inp["targetGlucose"], *TARGET_RANGE):
        return _refused("TARGET_OUT_OF_RANGE")
    if not _in_range(activity, *ACTIVITY_RANGE):
        return _refused("ACTIVITY_REDUCTION_OUT_OF_RANGE")
    if inp["penIncrement"] not in (0.5, 1):
        return _refused("PEN_INCREMENT_UNSUPPORTED")

    duration = config.get("iobDurationMinutes")
    duration = DEFAULT_IOB_DURATION_MINUTES if duration is None else duration
    if not _in_range(duration, *IOB_DURATION_RANGE):
        return _refused("IOB_DURATION_OUT_OF_RANGE")

    events = inp["activeInsulinEvents"]
    for event in events:
        if not (_finite(event.get("units")) and event["units"] > 0):
            return _refused("INSULIN_EVENT_INVALID")
        if not _finite(event.get("startedAt")):
            return _refused("INSULIN_EVENT_INVALID")
        if event["startedAt"] > inp["now"]:
            return _refused("INSULIN_EVENT_INVALID")

    # Gate 2: hypo lockout, before the staleness check.
    if inp["currentGlucose"] < HYPO_THRESHOLD_MGDL:
        return {"kind": "LOCKOUT", "reason": "GLUCOSE_BELOW_HYPO_THRESHOLD"}

    # Gates 3 and 4: the reading's age.
    age_minutes = (inp["now"] - inp["glucoseTimestamp"]) / MS_PER_MINUTE
    if age_minutes < 0:
        return _refused("GLUCOSE_TIMESTAMP_IN_FUTURE")
    if age_minutes > MAX_READING_AGE_MINUTES:
        return _refused("GLUCOSE_READING_STALE")

    # Gate 5: the human must have confirmed the carbs.
    if inp.get("carbsUserConfirmed") is not True:
        return _refused("CARBS_NOT_USER_CONFIRMED")

    # The formula block.
    food = inp["carbsGrams"] / inp["icr"]
    above_target = inp["currentGlucose"] > inp["targetGlucose"]

    # README "IOB policy": under 'reduce-total' the correction is taken SIGNED always, IOB is
    # subtracted with no clamp, and the zero floor moves from the correction to the total.
    reduce_total = (config.get("iobPolicy") or "correction-only") == "reduce-total"
    correction = (
        (inp["currentGlucose"] - inp["targetGlucose"]) / inp["isf"]
        if above_target or reduce_total
        else 0.0
    )

    iob = bilinear_iob(events, inp["now"], duration)
    if reduce_total:
        correction_after_iob = correction - iob
        uncapped_subtotal = food + correction_after_iob
        subtotal = max(0.0, uncapped_subtotal)
    else:
        correction_after_iob = max(0.0, correction - iob)
        uncapped_subtotal = food + correction_after_iob
        subtotal = uncapped_subtotal
    activity_units = subtotal * (activity / 100)
    pre_rounding = subtotal - activity_units
    total = round_to_increment(pre_rounding, inp["penIncrement"])

    warnings: list[str] = []
    if inp["currentGlucose"] < inp["targetGlucose"] and iob > 0:
        warnings.append("BELOW_TARGET_WITH_IOB")

    breakdown: dict[str, Any] = {
        "foodBolusUnits": food,
        "correctionBolusUnits": correction,
        "glucoseAboveTarget": above_target,
        "iobUnits": iob,
        "iobDurationMinutes": duration,
        "correctionAfterIobUnits": correction_after_iob,
        "iobSubtractedUnits": correction - correction_after_iob,
        "subtotalUnits": subtotal,
        "activityReductionPercent": activity,
        "activityReductionUnits": activity_units,
        "preRoundingTotalUnits": pre_rounding,
        "penIncrementUnits": inp["penIncrement"],
        "roundingAdjustmentUnits": total - pre_rounding,
        "totalUnits": total,
        "glucoseAgeMinutes": age_minutes,
        "warnings": warnings,
    }
    if reduce_total:
        breakdown["belowZeroFloorUnits"] = subtotal - uncapped_subtotal

    # Gate 6: the cap is checked against the UNROUNDED dose.
    if pre_rounding > SOFT_CAP_UNITS:
        return {
            "kind": "REQUIRES_HARD_CONFIRMATION",
            "reason": "DOSE_EXCEEDS_SOFT_CAP",
            "softCapUnits": SOFT_CAP_UNITS,
            "doseUnits": total,
            "breakdown": breakdown,
        }

    return {"kind": "RECOMMENDATION", "doseUnits": total, "breakdown": breakdown}


# --- case generation ----------------------------------------------------------------------

NOW = 1_767_268_800_000


def _case(inp: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    case: dict[str, Any] = {"input": inp, "expected": calculate_dose(inp, config)}
    if config:
        case["config"] = config
    return case


def _base(**over: Any) -> dict[str, Any]:
    inp: dict[str, Any] = {
        "carbsGrams": 60,
        "carbsUserConfirmed": True,
        "currentGlucose": 180,
        "glucoseTimestamp": NOW,
        "now": NOW,
        "icr": 10,
        "isf": 50,
        "targetGlucose": 110,
        "activeInsulinEvents": [],
        "penIncrement": 0.5,
    }
    inp.update(over)
    return inp


def boundary_cases() -> list[dict[str, Any]]:
    """Every boundary named in README.md and docs/traceability.md."""
    cases: list[dict[str, Any]] = []

    # hypo threshold
    for glucose in (20, 69, 69.99, 70, 70.01, 71, 599, 600, 601, 19, 19.99):
        cases.append(_case(_base(currentGlucose=glucose)))

    # carbs bounds
    for carbs in (-1, -0.01, 0, 0.5, 399.9, 400, 400.01, 401, 600, 1e6):
        cases.append(_case(_base(carbsGrams=carbs)))

    # reading age: 14:59 / 15:00 / 15:01 / future
    for age_ms in (0, 1, 14 * 60_000 + 59_000, 15 * 60_000, 15 * 60_000 + 1, 60 * 60_000, -1):
        cases.append(_case(_base(glucoseTimestamp=NOW - age_ms)))

    # ICR / ISF / target bounds
    for icr in (0.99, 1, 1.01, 149.99, 150, 150.01):
        cases.append(_case(_base(icr=icr)))
    for isf in (4.99, 5, 5.01, 299.99, 300, 300.01):
        cases.append(_case(_base(isf=isf)))
    for target in (69.99, 70, 70.01, 179.99, 180, 180.01):
        cases.append(_case(_base(targetGlucose=target)))

    # activity reduction
    for activity in (None, -0.01, 0, 25, 49.99, 50, 50.01):
        cases.append(_case(_base(activityReductionPercent=activity)))

    # pen increment
    for increment in (0.5, 1, 0.25, 2, 0, -0.5):
        cases.append(_case(_base(penIncrement=increment)))

    # the soft cap, against the UNROUNDED dose
    for carbs in (14.9, 15, 15.01, 15.04, 15.2, 15.5, 30):
        cases.append(_case(_base(carbsGrams=carbs, icr=1, currentGlucose=110)))

    # rounding ties at both increments
    for carbs, increment in (
        (42.5, 0.5),
        (42.6, 0.5),
        (45, 1),
        (45.1, 1),
        (2.5, 0.5),
        (7.5, 1),
    ):
        cases.append(_case(_base(carbsGrams=carbs, icr=10, currentGlucose=110, penIncrement=increment)))

    # IOB duration bounds, as config
    for duration in (179, 180, 181, 240, 299, 300, 301):
        cases.append(_case(_base(), {"iobDurationMinutes": duration}))

    # IOB curve: 0, knee, past knee, exactly duration, beyond
    for elapsed in (0, 1, 60, 119, 120, 121, 180, 239, 240, 241, 600):
        cases.append(
            _case(
                _base(
                    carbsGrams=0,
                    currentGlucose=300,
                    targetGlucose=100,
                    activeInsulinEvents=[{"units": 4, "startedAt": NOW - elapsed * 60_000}],
                )
            )
        )

    # malformed insulin events
    bad_events = [
        [{"units": 0, "startedAt": NOW}],
        [{"units": -1, "startedAt": NOW}],
        [{"units": float("nan"), "startedAt": NOW}],
        [{"units": 2, "startedAt": float("nan")}],
        [{"units": 2, "startedAt": NOW + 1}],
        [{"units": 2, "startedAt": NOW - 60_000}, {"units": -1, "startedAt": NOW}],
    ]
    for events in bad_events:
        cases.append(_case(_base(activeInsulinEvents=events)))

    # the BELOW_TARGET_WITH_IOB warning, and the same case without IOB
    cases.append(
        _case(
            _base(
                carbsGrams=60,
                icr=15,
                currentGlucose=75,
                targetGlucose=110,
                activeInsulinEvents=[{"units": 4, "startedAt": NOW}],
            )
        )
    )
    cases.append(_case(_base(carbsGrams=60, icr=15, currentGlucose=75, targetGlucose=110)))

    # unconfirmed carbs, and non-finite inputs
    cases.append(_case(_base(carbsUserConfirmed=False)))
    cases.append(_case(_base(carbsUserConfirmed=None)))
    for field in NUMERIC_FIELDS:
        for value in (float("nan"), float("inf"), float("-inf")):
            cases.append(_case(_base(**{field: value})))
    cases.append(_case(_base(activityReductionPercent=float("nan"))))

    return cases


def iob_policy_cases() -> list[dict[str, Any]]:
    """The 'reduce-total' policy at the boundaries that matter, mirroring R14."""
    reduce_total = {"iobPolicy": "reduce-total"}
    worked = {
        "carbsGrams": 60,
        "icr": 15,
        "isf": 50,
        "currentGlucose": 75,
        "targetGlucose": 110,
        "activeInsulinEvents": [{"units": 4, "startedAt": NOW}],
        "penIncrement": 0.5,
    }
    cases = []
    # The worked example, under BOTH policies, so a disagreement in either is caught.
    cases.append(_case(_base(**worked)))
    cases.append(_case(_base(**worked), reduce_total))
    cases.append(_case(_base(**worked), {"iobPolicy": "correction-only"}))
    # Below target with no IOB: the signed correction alone reduces the dose.
    cases.append(_case(_base(**{**worked, "activeInsulinEvents": []}), reduce_total))
    # Exactly at target.
    cases.append(_case(_base(**{**worked, "currentGlucose": 110}), reduce_total))
    # Above target, IOB exceeding the correction, so the food bolus is eaten into.
    cases.append(_case(_base(**{**worked, "currentGlucose": 120}), reduce_total))
    # Above target, correction exceeding IOB: both policies must agree here.
    agree = {**worked, "currentGlucose": 300, "activeInsulinEvents": [{"units": 1, "startedAt": NOW}]}
    cases.append(_case(_base(**agree)))
    cases.append(_case(_base(**agree), reduce_total))
    # A huge IOB: the floor must bite rather than going negative.
    cases.append(
        _case(_base(**{**worked, "activeInsulinEvents": [{"units": 30, "startedAt": NOW}]}), reduce_total)
    )
    # The gates stay upstream of the policy: a hypo still locks out, bad input still refuses.
    cases.append(_case(_base(**{**worked, "currentGlucose": 65}), reduce_total))
    cases.append(_case(_base(**{**worked, "isf": 0}), reduce_total))
    cases.append(_case(_base(**{**worked, "carbsGrams": 600}), reduce_total))
    # Combined with the other config knobs.
    cases.append(
        _case(_base(**worked), {"iobPolicy": "reduce-total", "iobDurationMinutes": 180})
    )
    cases.append(
        _case(
            _base(**{**worked, "activityReductionPercent": 50, "currentGlucose": 300}),
            reduce_total,
        )
    )
    # A dose large enough to trip the soft cap under both policies.
    big = {**worked, "carbsGrams": 300, "icr": 10, "currentGlucose": 400, "activeInsulinEvents": []}
    cases.append(_case(_base(**big)))
    cases.append(_case(_base(**big), reduce_total))
    return cases


def random_cases(count: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    cases: list[dict[str, Any]] = []
    for _ in range(count):
        events = [
            {
                "units": round(rng.uniform(0.5, 20), 2),
                "startedAt": NOW - rng.randint(0, 400) * 60_000,
            }
            for _ in range(rng.randint(0, 4))
        ]
        inp = _base(
            carbsGrams=round(rng.uniform(-10, 450), 2),
            carbsUserConfirmed=rng.random() < 0.9,
            currentGlucose=round(rng.uniform(15, 620), 1),
            glucoseTimestamp=NOW - rng.randint(0, 25) * 60_000,
            icr=round(rng.uniform(0.5, 160), 2),
            isf=round(rng.uniform(4, 320), 2),
            targetGlucose=round(rng.uniform(65, 190), 1),
            activeInsulinEvents=events,
            penIncrement=rng.choice([0.5, 1]),
            activityReductionPercent=rng.choice([None, 0, 10, 25, 50, 55]),
        )
        config: dict[str, Any] | None = None
        if rng.random() < 0.4:
            config = {"iobDurationMinutes": rng.choice([180, 200, 240, 280, 300, 320])}
        # A third of cases exercise the alternative policy, including alongside a custom duration.
        if rng.random() < 0.33:
            config = {**(config or {}), "iobPolicy": "reduce-total"}
        cases.append(_case(inp, config))
    return cases


#: JavaScript's JSON.parse rejects the NaN / Infinity tokens that Python's json.dump emits, so
#: non-finite numbers travel as sentinel strings and the TypeScript side revives them.
SENTINELS = {
    float("nan"): "__NaN__",
    float("inf"): "__Infinity__",
    float("-inf"): "__-Infinity__",
}


def _sanitize(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return "__NaN__"
        return "__Infinity__" if value > 0 else "__-Infinity__"
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--count", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=20261003)
    args = parser.parse_args()

    boundaries = boundary_cases() + iob_policy_cases()
    cases = boundaries + random_cases(args.count, args.seed)
    payload = {
        "generator": "differential/reference.py",
        "seed": args.seed,
        "boundaryCount": len(boundaries),
        "randomCount": args.count,
        "cases": cases,
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        # allow_nan=False so anything _sanitize missed is a loud failure, not silent bad JSON.
        json.dump(_sanitize(payload), handle, allow_nan=False)
    print(f"{len(cases)} cases ({len(boundaries)} boundary + {args.count} random) -> {args.out}")


if __name__ == "__main__":
    main()
