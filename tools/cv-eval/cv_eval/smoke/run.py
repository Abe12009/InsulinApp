"""Run a folder of your own meal photographs through the real vision endpoint.

## What this is for

Not "is the model accurate" - a handful of meals cannot answer that, and the scoring half of this
module is built to refuse to. It answers **"does the flow work at all"**: what fraction of real
responses survive contract validation, how long they take, and whether the numbers land in the right
postcode.

That matters because until this script runs, `HttpVisionClient` has never been executed. Every claim
this project makes about the vision path is a claim about a fake.

## Safety rails, and why each one

- **`--i-have-the-key-set` is required.** Without it the runner refuses, so no outbound call can
  happen from a stray shell-history line or a copied command.
- **`--dry-run` opens no socket.** It lists exactly what it would send, so the whole thing can be
  proven before a key is live.
- **A per-request timeout and a fixed delay between requests**, so a folder of thirty photos cannot
  hammer a vendor.
- **No photograph is ever copied.** Bytes are read, posted, and dropped; the log keeps a SHA-256
  prefix. The photo stays where you put it, outside the repository.

## Stdlib only, deliberately

`cv_eval` declares `dependencies = []` and its README says why: "a metric nobody can audit because it
is buried in a dependency is not much use in a safety argument". So the HTTP call is `urllib.request`
with a hand-built multipart body rather than `httpx`. Twenty saved lines are not worth quietly
breaking a documented property of the package.

## The contract is read a THIRD time here

The server validates with pydantic, the app validates in TypeScript, and this validates again. That
duplication is on purpose: three independent readings of one specification, and a disagreement between
them is a finding rather than a mystery. `tests/test_smoke.py` asserts all three reject the same
fixtures.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path

from .record import Outcome, RunRecord, write_predictions, write_run_log

#: Matches the engine's carb ceiling and the server's. An estimate above it is wrong, not informative.
MAX_CARBS_G = 400.0

#: Per-request ceiling, in seconds. Flagged as an assumption: 20 s is an engineer's guess at "a person
#: is standing in front of a meal and will not wait longer than this".
DEFAULT_TIMEOUT_SECONDS = 20.0

#: Seconds between requests. Not a rate limit anyone specified - a courtesy, so a thirty-photo folder
#: is not thirty simultaneous calls to someone else's service.
DEFAULT_DELAY_SECONDS = 1.0

BASES = {"user_count", "user_household_measure", "reference_object", "model_estimate"}

PREDICTOR_NAME = "vision-endpoint-smoke"


class Transport(Callable[[str, bytes, str, float], tuple[int, bytes]]):  # type: ignore[misc]
    """Documentation-only alias: (url, body, content_type, timeout) -> (status, body).

    Injected so every test runs without a socket. The default implementation is the only code in this
    package that touches the network.
    """


def urllib_transport(url: str, body: bytes, content_type: str, timeout: float) -> tuple[int, bytes]:
    """The one place a socket is opened. Raises `TimeoutError` on timeout, `OSError` otherwise."""
    request = urllib.request.Request(  # noqa: S310 - the URL comes from the operator, not a user
        url,
        data=body,
        method="POST",
        headers={"Content-Type": content_type, "Content-Length": str(len(body))},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        # A 4xx/5xx is an answer, not a transport failure: read the body so the detail is available.
        return int(exc.code), exc.read()
    except socket.timeout as exc:
        raise TimeoutError(str(exc)) from exc


def build_multipart(photo: bytes, filename: str, icr: float) -> tuple[bytes, str]:
    """A multipart/form-data body with one file part and one text part.

    Hand-built rather than pulled in from a dependency - see the module docstring. The boundary is a
    fresh uuid4 so it cannot collide with the photo's bytes.
    """
    boundary = f"----insuliscan{uuid.uuid4().hex}"
    crlf = b"\r\n"
    parts = [
        b"--" + boundary.encode() + crlf,
        f'Content-Disposition: form-data; name="photo"; filename="{filename}"'.encode() + crlf,
        b"Content-Type: image/jpeg" + crlf + crlf,
        photo,
        crlf,
        b"--" + boundary.encode() + crlf,
        b'Content-Disposition: form-data; name="icr"' + crlf + crlf,
        str(icr).encode(),
        crlf,
        b"--" + boundary.encode() + b"--" + crlf,
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------------------------------------
# The third reading of the contract
# ---------------------------------------------------------------------------------------------


def _range_problem(value: object, where: str) -> str | None:
    if not isinstance(value, dict):
        return f"{where} is not an object"
    for key in ("low_g", "central_g", "high_g"):
        number = value.get(key)
        if not isinstance(number, (int, float)) or isinstance(number, bool):
            return f"{where}.{key} is not a number"
    low, central, high = (float(value[k]) for k in ("low_g", "central_g", "high_g"))
    if not low >= 0:
        return f"{where}.low_g is negative"
    if not low <= central <= high:
        return f"{where} is not ordered low <= central <= high"
    if high > MAX_CARBS_G:
        return f"{where}.high_g exceeds the {MAX_CARBS_G:g} g ceiling"
    return None


def _item_problem(item: object, index: int) -> str | None:
    if not isinstance(item, dict):
        return f"items[{index}] is not an object"
    for key in ("label", "quantity"):
        text = item.get(key)
        if not isinstance(text, str) or text == "":
            return f"items[{index}].{key} is missing or empty"
    confidence = item.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return f"items[{index}].confidence is not a number"
    if not 0 <= float(confidence) <= 1:
        return f"items[{index}].confidence is outside 0-1"
    if item.get("basis") not in BASES:
        return f"items[{index}].basis is not one of {sorted(BASES)}"
    return _range_problem(item.get("carbs"), f"items[{index}].carbs")


def validate_body(body: object) -> tuple[str, str]:
    """Return `(kind, problem)`. `problem` is empty when the body satisfies the contract.

    `kind` is the declared kind even when the body is invalid, because "the model said ESTIMATE and
    then produced something unusable" is a different finding from "the model declined".
    """
    if not isinstance(body, dict):
        return "", "the body is not a JSON object"

    kind = body.get("kind")
    if kind not in {"ESTIMATE", "LOW_CONFIDENCE", "UNRECOGNIZED"}:
        return "", f"kind is {kind!r}, not one of ESTIMATE/LOW_CONFIDENCE/UNRECOGNIZED"

    version = body.get("model_version")
    if not isinstance(version, str) or version == "":
        return str(kind), "model_version is missing or empty"

    if kind != "ESTIMATE":
        reason = body.get("reason")
        if not isinstance(reason, str) or reason == "":
            return str(kind), f"{kind} carries no reason"
        return str(kind), ""

    items = body.get("items")
    if not isinstance(items, list) or len(items) == 0:
        return "ESTIMATE", "items is missing or empty"
    for index, item in enumerate(items):
        problem = _item_problem(item, index)
        if problem is not None:
            return "ESTIMATE", problem

    problem = _range_problem(body.get("total"), "total")
    if problem is not None:
        return "ESTIMATE", problem

    confidence = body.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return "ESTIMATE", "confidence is not a number"
    if not 0 <= float(confidence) <= 1:
        return "ESTIMATE", "confidence is outside 0-1"
    return "ESTIMATE", ""


# ---------------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------------


def read_manifest(path: Path) -> list[tuple[str, str]]:
    """`(meal_id, photo_filename)` pairs. Two columns, so the mapping is explicit rather than guessed
    from filenames - a photo named `IMG_4821.jpg` says nothing about which meal it is."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = {"meal_id", "photo_filename"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name}: missing columns {sorted(missing)}")
        pairs = [
            (row["meal_id"].strip(), row["photo_filename"].strip())
            for row in reader
            if row["meal_id"].strip() != ""
        ]
    if not pairs:
        raise ValueError(f"{path.name}: no rows")
    duplicates = {m for m, _ in pairs if [x for x, _ in pairs].count(m) > 1}
    if duplicates:
        raise ValueError(f"{path.name}: repeated meal_ids {sorted(duplicates)}")
    return pairs


def run_one(
    *,
    meal_id: str,
    photo_path: Path,
    icr: float,
    base_url: str,
    transport: Callable[[str, bytes, str, float], tuple[int, bytes]],
    timeout: float,
) -> RunRecord:
    """One photograph. Returns a record for every outcome; never raises for a request-side problem."""
    blank = {
        "meal_id": meal_id,
        "photo_filename": photo_path.name,
        "http_status": None,
        "contract_ok": False,
        "kind": "",
        "reason": "",
        "low_g": None,
        "central_g": None,
        "high_g": None,
        "confidence": None,
        "model_version": "",
    }

    try:
        photo = photo_path.read_bytes()
    except OSError as exc:
        return RunRecord(
            **{**blank, "outcome": Outcome.PHOTO_UNREADABLE, "latency_ms": 0.0,
               "failure_detail": f"could not read the file: {exc}", "photo_bytes": 0,
               "sha256_16": ""},
        )

    digest = hashlib.sha256(photo).hexdigest()[:16]
    blank = {**blank, "photo_bytes": len(photo), "sha256_16": digest}
    body, content_type = build_multipart(photo, photo_path.name, icr)
    url = f"{base_url.rstrip('/')}/v1/estimate-carbs"

    started = time.monotonic()
    try:
        status, raw = transport(url, body, content_type, timeout)
    except TimeoutError as exc:
        return RunRecord(**{**blank, "outcome": Outcome.TIMEOUT,
                            "latency_ms": (time.monotonic() - started) * 1000,
                            "failure_detail": f"timed out after {timeout}s: {exc}"})
    except OSError as exc:
        return RunRecord(**{**blank, "outcome": Outcome.TRANSPORT_ERROR,
                            "latency_ms": (time.monotonic() - started) * 1000,
                            "failure_detail": f"{type(exc).__name__}: {exc}"})
    latency_ms = (time.monotonic() - started) * 1000

    if status != 200:
        detail = raw.decode("utf-8", errors="replace")[:200]
        return RunRecord(**{**blank, "outcome": Outcome.HTTP_ERROR, "latency_ms": latency_ms,
                            "http_status": status, "failure_detail": f"HTTP {status}: {detail}"})

    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return RunRecord(**{**blank, "outcome": Outcome.CONTRACT_FAILED, "latency_ms": latency_ms,
                            "http_status": status,
                            "failure_detail": f"body was not JSON: {exc}"})

    kind, problem = validate_body(parsed)
    version = parsed.get("model_version", "") if isinstance(parsed, dict) else ""
    reason = parsed.get("reason", "") if isinstance(parsed, dict) else ""

    if problem != "":
        return RunRecord(**{**blank, "outcome": Outcome.CONTRACT_FAILED, "latency_ms": latency_ms,
                            "http_status": status, "kind": kind, "reason": str(reason),
                            "model_version": str(version), "failure_detail": problem})

    if kind != "ESTIMATE":
        return RunRecord(**{**blank, "outcome": Outcome(kind), "latency_ms": latency_ms,
                            "http_status": status, "contract_ok": True, "kind": kind,
                            "reason": str(reason), "model_version": str(version),
                            "failure_detail": ""})

    total = parsed["total"]
    return RunRecord(**{**blank, "outcome": Outcome.ESTIMATE, "latency_ms": latency_ms,
                        "http_status": status, "contract_ok": True, "kind": "ESTIMATE",
                        "reason": "", "low_g": float(total["low_g"]),
                        "central_g": float(total["central_g"]),
                        "high_g": float(total["high_g"]),
                        "confidence": float(parsed["confidence"]),
                        "model_version": str(version), "failure_detail": ""})


def run_folder(
    *,
    photos_dir: Path,
    manifest: list[tuple[str, str]],
    icr: float,
    base_url: str,
    transport: Callable[[str, bytes, str, float], tuple[int, bytes]],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    delay: float = DEFAULT_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    on_record: Callable[[RunRecord], None] | None = None,
) -> list[RunRecord]:
    records: list[RunRecord] = []
    for index, (meal_id, filename) in enumerate(manifest):
        if index > 0 and delay > 0:
            sleep(delay)
        record = run_one(
            meal_id=meal_id,
            photo_path=photos_dir / filename,
            icr=icr,
            base_url=base_url,
            transport=transport,
            timeout=timeout,
        )
        records.append(record)
        if on_record is not None:
            on_record(record)
    return records


# ---------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------


KEY_FLAG_HELP = (
    "Confirm the vision API key is set in the SERVER environment. Required: without it this "
    "refuses to run, so no outbound call can happen by accident."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cv_eval.smoke.run",
        description=(
            "Run your own meal photographs through the real vision endpoint and record what came "
            "back. Answers 'does the flow work', not 'is the model accurate'. Photos are never "
            "copied; only a SHA-256 prefix is logged."
        ),
    )
    parser.add_argument("--photos", required=True, type=Path, help="folder holding your photographs")
    parser.add_argument("--manifest", required=True, type=Path, help="CSV: meal_id, photo_filename")
    parser.add_argument("--out-dir", required=True, type=Path, help="where the two CSVs are written")
    parser.add_argument("--base-url", default="http://localhost:8000", help="the API base URL")
    parser.add_argument("--icr", required=True, type=float, help="your carb ratio, for the log only")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS)
    parser.add_argument("--dry-run", action="store_true", help="list what would be sent; open no socket")
    parser.add_argument("--i-have-the-key-set", action="store_true", help=KEY_FLAG_HELP)
    args = parser.parse_args(argv)

    try:
        manifest = read_manifest(args.manifest)
    except (OSError, ValueError) as exc:
        print(f"manifest unusable: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(f"DRY RUN - no request will be made. {len(manifest)} photo(s) would be sent to")
        print(f"  {args.base_url.rstrip('/')}/v1/estimate-carbs  (timeout {args.timeout}s, delay {args.delay}s)")
        missing = 0
        for meal_id, filename in manifest:
            path = args.photos / filename
            exists = path.is_file()
            size = path.stat().st_size if exists else 0
            if not exists:
                missing += 1
            print(f"  {meal_id:24} {filename:32} {'ok' if exists else 'MISSING':>8} {size:>9} bytes")
        print(f"\n{len(manifest) - missing} readable, {missing} missing.")
        print("No photograph is copied anywhere; only a SHA-256 prefix would be logged.")
        return 0 if missing == 0 else 1

    if not args.i_have_the_key_set:
        print(
            "Refusing to run: pass --i-have-the-key-set to confirm the vision API key is set in the\n"
            "server environment. This exists so an outbound call cannot happen by accident.\n"
            "Use --dry-run to see what would be sent.",
            file=sys.stderr,
        )
        return 2

    print(f"Running {len(manifest)} photo(s) against {args.base_url} ...")
    records = run_folder(
        photos_dir=args.photos,
        manifest=manifest,
        icr=args.icr,
        base_url=args.base_url,
        transport=urllib_transport,
        timeout=args.timeout,
        delay=args.delay,
        on_record=lambda r: print(
            f"  {r.meal_id:24} {r.outcome.value:17} {r.latency_ms:7.0f} ms"
            + (f"  {r.failure_detail}" if r.failure_detail else "")
        ),
    )

    write_run_log(args.out_dir / "run-log.csv", records)
    write_predictions(args.out_dir / "predictions.csv", records, PREDICTOR_NAME)
    print(f"\nWrote {args.out_dir / 'run-log.csv'} and {args.out_dir / 'predictions.csv'}")
    print("Score it with: python -m cv_eval.smoke.score --ground-truth <csv> --run-dir <dir>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
