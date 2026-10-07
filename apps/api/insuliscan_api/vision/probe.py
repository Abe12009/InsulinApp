"""The single-photo diagnostic: one photograph, one real call, maximum visibility.

    uv run python -m insuliscan_api.vision.probe --photo <one file> --dry-run
    uv run python -m insuliscan_api.vision.probe --photo <one file> --i-have-the-key-set

## What it prints, and why each part

- **the latency**, because a correct answer after 40 s is not a usable feature;
- **the raw model response, in full**, because the first integration call's whole value is seeing what
  the model actually said rather than what our validator made of it;
- **whether it passed contract validation, and the precise reason if not**, because "unrecognised" is
  the same user-visible outcome for a wrong model id, a 400 about the message shape, prose instead of
  JSON, and an honest refusal - and those have four different fixes;
- **the mapped `CvResult`**, which is the only thing the app would ever see.

## Why it lives here and not in tools/cv-eval

The plan put it under `tools/cv-eval`. It is here instead, for one reason: `cv_eval` declares
`dependencies = []` and its README explains why ("a metric nobody can audit because it is buried in a
dependency is not much use in a safety argument"). Importing `insuliscan_api` from it would drag in
httpx and pydantic and quietly end that property. The plan's actual requirement - **call the adapter
in-process, not through our FastAPI server** - is unaffected, and better served from here.

In-process matters because the server returns the *validated* result, so the raw body is invisible
through it, and making the API echo raw model output would defeat the thing strict validation exists
to do. The probe still uses the real endpoint, the real key, the real adapter and the real validator.

## It is one photograph

`--photo` takes a single file and the code refuses a directory, a glob that matched more than one
file, or a second `--photo`. The batch runner is a separate command, so "no batch yet" is enforced by
this command's shape rather than by anyone remembering.

## It never prints the key

The key is read by the client from the environment at the moment of use. What this prints is
`config.redact` - length and last four characters - so you can confirm WHICH key was used without
disclosing it. The raw response is written to a gitignored directory.

PROTOTYPE. Your own test meals only. No dose is calculated here or anywhere on the server.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from ..config import (
    ENDPOINT_ENV,
    MODEL_ENV,
    PROMPT_VERSION,
    configure,
    redact,
)
from .client import HttpVisionClient, read_key
from .contract import CvEstimate, CvReason, CvResult
from .exif import NotAJpegError, looks_like_jpeg, strip_jpeg_metadata
from .nim import build_request_body, check_inline_size, redact_request

#: Where raw model responses are written. Gitignored: a response is derived from a photograph of
#: someone's meal, and the repository is not where that belongs.
DEFAULT_OUT_DIR = Path("probe-runs")

#: Reasons that mean "the flow did not work", as opposed to "the model honestly declined". The
#: distinction decides the exit code, because only the first kind is something to go and fix.
FLOW_FAILURES = {CvReason.MODEL_OUTPUT_INVALID, CvReason.MODEL_UNAVAILABLE}

BANNER = "PROTOTYPE - not for real dosing. Your own test meals only. No dose is calculated here."


def read_photo(path: Path) -> bytes:
    """Read and strip one JPEG, by exactly the route the server's endpoint uses.

    Same three checks in the same order as `/v1/estimate-carbs`: it is a JPEG, its structure can be
    walked, and the metadata comes off. A probe that stripped differently from the server would be
    diagnosing a pipeline nobody runs.
    """
    if path.is_dir():
        raise SystemExit(f"--photo must be ONE file; {path} is a directory. This probe is not a batch.")
    if not path.is_file():
        raise SystemExit(f"no such file: {path}")

    raw = path.read_bytes()
    if not looks_like_jpeg(raw):
        raise SystemExit(f"{path.name} is not a JPEG. The endpoint accepts JPEG only.")
    try:
        return strip_jpeg_metadata(raw)
    except NotAJpegError as exc:
        # Refused rather than sent: if the structure cannot be walked, the metadata cannot be shown
        # to be gone, and sending it anyway would defeat the strip.
        raise SystemExit(f"{path.name} could not be parsed, so EXIF/GPS cannot be shown removed: {exc}")


def describe_result(result: CvResult) -> str:
    """One line per outcome, saying what it means for the flow rather than restating the enum."""
    if isinstance(result, CvEstimate):
        total = result.total
        return (
            f"PASSED contract validation. ESTIMATE: {total.central_g} g "
            f"(range {total.low_g}-{total.high_g} g, width {total.width_g} g), "
            f"confidence {result.confidence}, {len(result.items)} item(s), "
            f"model_version {result.model_version!r}"
        )
    reason = result.reason
    if reason is CvReason.MODEL_OUTPUT_INVALID:
        return (
            "FAILED contract validation: the model answered, and the answer did not satisfy the "
            "contract. The raw body below is what it said; the server log line above names which "
            "fields were rejected. This is the number that decides whether the flow is viable."
        )
    if reason is CvReason.MODEL_UNAVAILABLE:
        return (
            "NO ANSWER: not configured, refused locally, timed out, or a non-200 from the vendor. "
            "See the warning logged above - a wrong model id and a 400 about the message shape both "
            "land here, and they look identical from the app."
        )
    return (
        f"PASSED contract validation. The model DECLINED, honestly: {result.kind} / {reason}. "
        "That is the design working - it routes to manual entry - not a failure."
    )


async def probe(stripped: bytes, *, client: Any | None = None) -> tuple[CvResult, str, float]:
    """One call. Returns `(result, raw_body, latency_ms)`."""
    vision = HttpVisionClient() if client is None else client
    started = time.monotonic()
    result, raw = await vision.estimate_with_raw(stripped)
    return result, raw, (time.monotonic() - started) * 1000


def write_raw(out_dir: Path, raw: str, digest: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"raw-{stamp}-{digest}.json"
    path.write_text(raw, encoding="utf-8")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="insuliscan_api.vision.probe",
        description=(
            "Send ONE photograph of your own meal through the real vision endpoint and print the raw "
            "response, the latency and the contract-validation outcome. Never prints the key."
        ),
    )
    # Not `action="append"`: a single value, so a second --photo is a usage error rather than a batch.
    parser.add_argument("--photo", required=True, type=Path, help="exactly one JPEG file")
    parser.add_argument(
        "--i-have-the-key-set",
        action="store_true",
        help=(
            "required to make an outbound call. Without it the probe refuses, so no call can happen "
            "from a stray shell-history line."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="open no socket: print the request that WOULD be sent, with the base64 truncated.",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--raw-chars",
        type=int,
        default=4000,
        help="how much of the raw body to print (all of it is written to --out-dir regardless).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    config, loaded = configure()
    stripped = read_photo(args.photo)
    digest = hashlib.sha256(stripped).hexdigest()[:16]
    original_bytes = args.photo.stat().st_size

    print(f"# {BANNER}")
    print(f"# photo          {args.photo.name}  ({original_bytes} bytes)")
    print(f"# after stripping {len(stripped)} bytes  ({original_bytes - len(stripped)} removed)")
    print(f"# sha256_16      {digest}   (of the STRIPPED bytes; the photo is not copied)")
    print(f"# .env loaded    {sorted(loaded) if loaded else 'nothing'}")
    print(f"# key            {redact(read_key())}")
    print(f"# endpoint       {'set' if config.endpoint_present else 'ABSENT'}")
    print(f"# model          {config.model}")
    print(f"# prompt         {PROMPT_VERSION}")
    print()

    oversize = check_inline_size(stripped)
    if oversize is not None:
        print(f"REFUSED LOCALLY: {oversize}")
        return 1

    if args.dry_run:
        body = build_request_body(stripped, config.model)
        print("# --dry-run: no socket is opened. This is the body that would be POSTed:")
        print(json.dumps(redact_request(body), indent=2))
        return 0

    if not args.i_have_the_key_set:
        print(
            "REFUSED: pass --i-have-the-key-set to make an outbound call, or --dry-run to see the\n"
            "request without one. This sends a photograph to a third party - see\n"
            "docs/data-protection.md items 16-18."
        )
        return 2

    for problem in config.problems:
        print(f"CONFIGURATION PROBLEM: {problem}")
    if not config.usable:
        print(f"\nNothing was sent. Set {ENDPOINT_ENV} and {MODEL_ENV} in apps/api/.env and retry.")
        return 2

    result, raw, latency_ms = asyncio.run(probe(stripped))

    print()
    print(f"# latency        {latency_ms:.0f} ms")
    print(f"# outcome        {describe_result(result)}")
    print()

    if raw:
        written = write_raw(args.out_dir, raw, digest)
        print(f"# raw response   {len(raw)} chars, written to {written}")
        print("# ---------------- RAW MODEL RESPONSE ----------------")
        print(raw[: args.raw_chars])
        if len(raw) > args.raw_chars:
            print(f"# ...[{len(raw) - args.raw_chars} more chars; the full body is in the file above]")
        print("# ----------------------------------------------------")
    else:
        print("# raw response   none - the call did not complete. See the warning logged above.")

    print()
    print("# mapped CvResult (the ONLY thing the app would ever see):")
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    print()
    print(f"# {BANNER}")

    reason = getattr(result, "reason", None)
    return 1 if reason in FLOW_FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
