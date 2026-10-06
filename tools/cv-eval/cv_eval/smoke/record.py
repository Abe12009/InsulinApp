"""The two files a smoke run writes, and why there are two.

A smoke run has to answer two different questions with two different audiences:

- **Does the flow work?** Latency, validation-failure rate, timeout rate. That is `run-log.csv`, and
  it is the question a handful of meals can actually answer.
- **Are the numbers in the right postcode?** MAE, bias, coverage, dose error. That is
  `predictions.csv`, written in exactly `groundtruth.PREDICTION_COLUMNS` so the EXISTING scorer
  (`python -m cv_eval`) consumes it with no new metric code at all.

Keeping them separate matters: a run log row exists for every photograph, including the ones that
produced no estimate, while a predictions row only ever carries numbers when the model committed to
them. Merging the two would mean either losing the failures or inventing numbers for them.

**No photograph is ever copied anywhere.** The run log keeps a SHA-256 prefix so a row can be traced
back to a file you still hold, which is the practical form of data-protection item 11's question about
whether a hash is acceptable where the image is not.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from pathlib import Path

from ..groundtruth import PREDICTION_COLUMNS


class Outcome(StrEnum):
    """A closed set, so the rates in the reliability report are countable rather than inferred.

    The distinctions are the ones that change what you would do next:
    - `ESTIMATE` - the model committed to numbers and they satisfied the contract.
    - `LOW_CONFIDENCE` / `UNRECOGNIZED` - the model declined. **Not a failure.** An honest refusal is
      the system working, and counting it as a failure would punish exactly the behaviour the design
      asks for.
    - `CONTRACT_FAILED` - the model answered and the answer was not usable. This is the number that
      decides whether the feature is viable at all.
    - `TIMEOUT` - no answer in time. A dose suggestion that arrives after a minute is not a feature.
    - `HTTP_ERROR` - our server said no (413/415/503). Distinguished from the above because the fix is
      ours, not the vendor's.
    - `TRANSPORT_ERROR` - no connection, DNS, TLS. Usually the environment, not the flow.
    - `PHOTO_UNREADABLE` - the file could not be read at all, so nothing was sent.
    """

    ESTIMATE = "ESTIMATE"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    UNRECOGNIZED = "UNRECOGNIZED"
    CONTRACT_FAILED = "CONTRACT_FAILED"
    TIMEOUT = "TIMEOUT"
    HTTP_ERROR = "HTTP_ERROR"
    TRANSPORT_ERROR = "TRANSPORT_ERROR"
    PHOTO_UNREADABLE = "PHOTO_UNREADABLE"

    @property
    def is_estimate(self) -> bool:
        return self is Outcome.ESTIMATE

    @property
    def is_abstention(self) -> bool:
        """The model declined, honestly. Reported separately from every kind of failure."""
        return self in {Outcome.LOW_CONFIDENCE, Outcome.UNRECOGNIZED}

    @property
    def is_failure(self) -> bool:
        """Something went wrong that a user would experience as the feature not working."""
        return not self.is_estimate and not self.is_abstention


@dataclass(frozen=True)
class RunRecord:
    """One photograph's trip through the endpoint. Written for every photo, estimate or not."""

    meal_id: str
    photo_filename: str
    outcome: Outcome
    #: Wall-clock milliseconds for the whole request, including our server's own work. Measured even
    #: for failures, because a slow failure and a fast one mean different things.
    latency_ms: float
    http_status: int | None
    #: Did the body satisfy the contract? False for every non-200 and every schema violation.
    contract_ok: bool
    #: WHY it failed, when it did. The actionable half: "which validator rejected it".
    failure_detail: str
    kind: str
    reason: str
    low_g: float | None
    central_g: float | None
    high_g: float | None
    confidence: float | None
    model_version: str
    photo_bytes: int
    #: First 16 hex characters of the SHA-256 of the file as read. Enough to tie a row to a photo you
    #: still hold; not the photo.
    sha256_16: str


RUN_LOG_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(RunRecord))


def write_run_log(path: Path, records: list[RunRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RUN_LOG_COLUMNS)
        writer.writeheader()
        for record in records:
            row = asdict(record)
            row["outcome"] = record.outcome.value
            writer.writerow({k: "" if v is None else v for k, v in row.items()})


def read_run_log(path: Path) -> list[RunRecord]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = set(RUN_LOG_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name}: missing columns {sorted(missing)}")
        return [_record_from_row(row) for row in reader]


def _opt_float(raw: str) -> float | None:
    return None if raw.strip() == "" else float(raw)


def _record_from_row(row: dict[str, str]) -> RunRecord:
    return RunRecord(
        meal_id=row["meal_id"].strip(),
        photo_filename=row["photo_filename"].strip(),
        outcome=Outcome(row["outcome"].strip()),
        latency_ms=float(row["latency_ms"]),
        http_status=None if row["http_status"].strip() == "" else int(row["http_status"]),
        contract_ok=row["contract_ok"].strip().lower() == "true",
        failure_detail=row["failure_detail"],
        kind=row["kind"].strip(),
        reason=row["reason"].strip(),
        low_g=_opt_float(row["low_g"]),
        central_g=_opt_float(row["central_g"]),
        high_g=_opt_float(row["high_g"]),
        confidence=_opt_float(row["confidence"]),
        model_version=row["model_version"].strip(),
        photo_bytes=int(row["photo_bytes"]),
        sha256_16=row["sha256_16"].strip(),
    )


def write_predictions(path: Path, records: list[RunRecord], predictor_name: str) -> None:
    """Write the predictions CSV the EXISTING scorer reads.

    The shape is `groundtruth.PREDICTION_COLUMNS`, not a shape of this module's invention, which is
    what makes `python -m cv_eval` able to score a smoke run with no new metric code.

    Two rules enforced here, both of them `load_predictions`'s rules rather than ours:

    - a non-ESTIMATE carries **no numbers at all** - an estimate the model declined to make must not
      arrive downstream as a number with a caveat;
    - a non-ESTIMATE must carry a **reason**, so the abstention is attributable.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PREDICTION_COLUMNS))
        writer.writeheader()
        for record in records:
            if record.outcome.is_estimate:
                writer.writerow(
                    {
                        "meal_id": record.meal_id,
                        "kind": "ESTIMATE",
                        "central_g": record.central_g,
                        "low_g": record.low_g,
                        "high_g": record.high_g,
                        "confidence": record.confidence,
                        "reason": "",
                        "predictor_name": predictor_name,
                        "predictor_version": record.model_version or "unknown",
                    }
                )
                continue

            # Everything else is an abstention as far as scoring is concerned. A timeout and a
            # polite refusal are different operationally - the run log keeps that - but identical
            # here: neither produced a number, and neither may be scored as an error.
            kind = (
                record.outcome.value
                if record.outcome.is_abstention
                else "UNRECOGNIZED"
            )
            writer.writerow(
                {
                    "meal_id": record.meal_id,
                    "kind": kind,
                    "central_g": "",
                    "low_g": "",
                    "high_g": "",
                    "confidence": "",
                    "reason": record.reason or record.outcome.value,
                    "predictor_name": predictor_name,
                    "predictor_version": record.model_version or "unknown",
                }
            )
