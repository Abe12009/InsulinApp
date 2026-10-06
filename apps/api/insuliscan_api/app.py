"""The API's first and only HTTP endpoint: estimate carbohydrate from a photo.

Until now `apps/api` was schema and migrations with no web layer, and both READMEs claimed the app
makes no backend calls. This is the change that makes that false, so it carries the guards that
change needs.

## What this endpoint will not do

- **It will not store the photograph.** The bytes are read into memory, size-capped, stripped and
  forwarded, then dropped when the request ends. No filesystem write, no database row, no new column.
- **It will not leak the key.** `INSULISCAN_VISION_API_KEY` is read inside the server process only,
  travels to the vendor in a header, and appears in no response and no log line. A test asserts that.
- **It will not return an error for a model-side problem.** Timeout, malformed output, vendor outage
  and an unrecognisable plate are all 200 responses carrying a union variant that routes the app to
  manual entry. The user's experience of all of them is the same and is the one that always worked.

## The demo guard

`docs/data-protection.md` items 16-18 are open questions for a lawyer: whether a meal photograph is
health data, whether sending one to a hosted model is a cross-border transfer needing CNDP
authorisation, and whether stripping EXIF is sufficient when third parties may be in frame. Until
those are answered this endpoint may only ever see the developer's own food, so the constraint is
executable rather than documentary: without `VISION_DEMO_ACK=own-photos-only` it refuses to answer.

That is not a security control - anyone who can set the variable can set it. It is a guard against
forgetting, which is the realistic failure mode for a prototype that outlives its README.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import os
import time

from fastapi import Depends, FastAPI, File, Form, Response, UploadFile, status

from .config import (
    DEMO_ACK_ENV,
    DEMO_ACK_VALUE,
    configure,
    log_startup_configuration,
    read_vision_config,
)
from .vision.client import HttpVisionClient, VisionClient, read_key
from .vision.contract import CvEstimate, CvReason, CvResult, unrecognized
from .vision.exif import NotAJpegError, looks_like_jpeg, strip_jpeg_metadata

logger = logging.getLogger("insuliscan.vision")

#: Phone photos are routinely 3-6 MB. 12 MB leaves headroom without letting an upload be a denial of
#: service, and the body is held in memory.
MAX_UPLOAD_BYTES = 12 * 1024 * 1024

DEMO_ACK_MESSAGE = (
    "Vision estimation is disabled. This endpoint sends a photograph to a third-party model while "
    "the data-protection questions in docs/data-protection.md items 16-18 are still open, so it is "
    f"restricted to the developer's own test meals. Set {DEMO_ACK_ENV}={DEMO_ACK_VALUE} to enable "
    "it, and read those items before pointing it at anyone else's photograph."
)


def demo_ack_given() -> bool:
    return os.environ.get(DEMO_ACK_ENV) == DEMO_ACK_VALUE


def get_vision_client() -> VisionClient:
    """Overridden in tests via `app.dependency_overrides`, which is the whole reason it exists."""
    return HttpVisionClient()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Load apps/api/.env and say what was found, in terms that cannot disclose the key.

    At startup rather than per-request, so a missing or placeholder key is visible the moment the
    server comes up instead of as a stream of silent fallbacks to manual entry.
    """
    config, loaded = configure()
    log_startup_configuration(config, loaded)
    yield


app = FastAPI(
    lifespan=lifespan,
    title="InsuliScan API (PROTOTYPE)",
    description=(
        "PROTOTYPE - NOT FOR REAL DOSING. Synthetic data and the developer's own test meals only. "
        "One endpoint: carbohydrate estimation from a photograph, which is advisory and never "
        "reaches the dosing engine. The engine only ever receives a number the user typed."
    ),
    version="0.0.0",
)


@app.get("/health")
def health() -> dict[str, object]:
    """Reports what is configured, never WHAT it is configured with."""
    return {
        "status": "ok",
        "prototype": True,
        "vision_demo_ack": demo_ack_given(),
        # Reported so a misconfiguration is visible without reading the server log. Boolean only:
        # /health is the endpoint most likely to be exposed or pasted into a ticket.
        "vision_key_is_placeholder": read_vision_config().key_is_placeholder,
        # Whether a usable key is present - NEVER the key, and never even its redaction here,
        # because /health is the endpoint most likely to be exposed or pasted into a ticket.
        "vision_configured": bool(read_key()),
    }


@app.post("/v1/estimate-carbs", response_model=None)
async def estimate_carbs(
    response: Response,
    photo: UploadFile = File(...),
    icr: float = Form(...),
    client: VisionClient = Depends(get_vision_client),
) -> CvResult | dict[str, str]:
    """Estimate carbohydrate from one photograph.

    `icr` is accepted so the LOG can record the dose consequence of the range the model returned -
    a 40 g band means something different at a ratio of 5 than at 15. It is NOT used to compute
    anything returned to the app, and no dose is calculated here or anywhere on the server.
    """
    if not demo_ack_given():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"detail": DEMO_ACK_MESSAGE}

    # A placeholder key fails HERE with a sentence, rather than being sent to the vendor and coming
    # back as a silent fallback to manual entry. The fallback is correct behaviour but gives the
    # operator no idea why nothing is ever estimated, which is the failure mode worth preventing.
    config = read_vision_config()
    if config.key_is_placeholder:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"detail": " ".join(config.problems)}

    raw = await photo.read()

    if len(raw) > MAX_UPLOAD_BYTES:
        logger.info("upload rejected: %s bytes exceeds the cap", len(raw))
        response.status_code = status.HTTP_413_CONTENT_TOO_LARGE
        return {"detail": f"Photo exceeds {MAX_UPLOAD_BYTES} bytes."}

    if not looks_like_jpeg(raw):
        response.status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
        return {"detail": "Only JPEG is accepted."}

    try:
        stripped = strip_jpeg_metadata(raw)
    except NotAJpegError as exc:
        # Refused rather than forwarded: if the structure cannot be walked, the metadata cannot be
        # shown to be gone, and forwarding it anyway would defeat the strip.
        logger.info("upload rejected: %s", exc)
        response.status_code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
        return {"detail": "That file is not a readable JPEG."}

    removed = len(raw) - len(stripped)
    started = time.monotonic()
    result = await client.estimate(stripped)
    elapsed_ms = (time.monotonic() - started) * 1000

    _log_estimate(result, icr=icr, stripped=stripped, removed_bytes=removed, elapsed_ms=elapsed_ms)
    return result


def _log_estimate(
    result: CvResult,
    *,
    icr: float,
    stripped: bytes,
    removed_bytes: int,
    elapsed_ms: float,
) -> None:
    """Log the ESTIMATE, never the photograph.

    The digest is of the stripped bytes, so a later report can be correlated with a request without
    retaining the image. Whether even a hash is acceptable where the image is not is a question for a
    lawyer - assumption 11 - because a hash is still a unique identifier for a photograph someone
    might hold a copy of.
    """
    digest = hashlib.sha256(stripped).hexdigest()[:16]
    common = {
        "photo_sha256_16": digest,
        "metadata_bytes_removed": removed_bytes,
        "icr_g_per_u": icr,
        "elapsed_ms": round(elapsed_ms, 1),
        "model_version": result.model_version,
        "kind": result.kind,
    }

    if isinstance(result, CvEstimate):
        logger.info(
            "estimate %s",
            {
                **common,
                "total_low_g": result.total.low_g,
                "total_central_g": result.total.central_g,
                "total_high_g": result.total.high_g,
                # The dose consequence of the band, which is why icr is accepted at all. Unrounded
                # and never returned to the app.
                "band_units_at_icr": round(result.total.width_g / icr, 2) if icr > 0 else None,
                "confidence": result.confidence,
                "items": [
                    {
                        "label": item.label,
                        "quantity": item.quantity,
                        "low_g": item.carbs.low_g,
                        "central_g": item.carbs.central_g,
                        "high_g": item.carbs.high_g,
                        "confidence": item.confidence,
                        "basis": item.basis,
                    }
                    for item in result.items
                ],
            },
        )
        return

    logger.info("estimate %s", {**common, "reason": getattr(result, "reason", CvReason.MODEL_UNAVAILABLE)})
