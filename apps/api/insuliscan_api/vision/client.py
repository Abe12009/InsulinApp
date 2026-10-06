"""The vision-model boundary: a Protocol, a real client, and the rule that failures are not errors.

Two implementations are expected: `HttpVisionClient` here, and a fake in the tests. The endpoint
receives one by dependency injection and cannot tell them apart, which is what makes every contract
variant testable without a network, a key, or a bill.

**The real client in this file has never been executed.** A key may now exist in `apps/api/.env`
(gitignored, never committed), but no outbound call has been made from this repository. It is written
to be correct and is wired into the app, and every assertion this project makes about the vision path
is still an assertion about the FAKE. A reviewer should treat `HttpVisionClient` as unverified code.

The key is read from the environment at the moment of use and travels to the vendor in an
`Authorization` header. It is never logged, never returned, never put in a URL or query string, and
never stored in an object that could end up in a traceback - see `config.redact`.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Protocol

import httpx

# Environment variable names are owned by `config`, so the server and the client cannot disagree
# about what the key is called. The key itself is read only here and in `config` - both of which run
# inside the server process and neither of which logs it.
from ..config import ENDPOINT_ENV, KEY_ENV, LEGACY_KEY_ENV, MODEL_ENV
from .contract import CvReason, CvResult, unrecognized

logger = logging.getLogger("insuliscan.vision")

#: Hard ceiling on the vision call. A user is standing in front of a meal; a dose suggestion that
#: arrives after a minute is not a feature. On timeout the answer is "type it in yourself".
VISION_TIMEOUT_SECONDS = 12.0



class VisionClient(Protocol):
    """Turns stripped JPEG bytes into a validated `CvResult`.

    Implementations must NEVER raise for a model-side problem. A timeout, a refusal, a malformed
    body and a 500 from the vendor are all outcomes to be reported as `UNRECOGNIZED`, because the
    caller's only sensible response to any of them is identical: fall back to manual entry. Raising
    would turn a routine outcome into a 500 the user has to interpret.
    """

    async def estimate(self, jpeg: bytes) -> CvResult: ...


def read_key() -> str | None:
    """The NVIDIA name wins; the vendor-neutral name is still honoured so an old export keeps working.

    A placeholder is deliberately NOT filtered here: `config.read_vision_config` reports it loudly at
    startup, and this function's job is to answer "is there a value", not to re-judge it mid-request.
    """
    return os.environ.get(KEY_ENV) or os.environ.get(LEGACY_KEY_ENV)


def vision_is_configured() -> bool:
    return bool(read_key()) and bool(os.environ.get(ENDPOINT_ENV))


class HttpVisionClient:
    """Calls a hosted vision model over HTTPS.

    NEVER EXECUTED in this repository. See the module docstring.
    """

    def __init__(self, timeout_seconds: float = VISION_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout_seconds

    async def estimate(self, jpeg: bytes) -> CvResult:
        key = read_key()
        endpoint = os.environ.get(ENDPOINT_ENV)
        if not key or not endpoint:
            logger.warning("vision not configured; falling back to manual entry")
            return unrecognized(CvReason.MODEL_UNAVAILABLE)

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    endpoint,
                    # The key travels in a header, never in a URL, a query string or a log line.
                    headers={"Authorization": f"Bearer {key}"},
                    content=jpeg,
                    params={"model": os.environ.get(MODEL_ENV, "unset")},
                )
        except httpx.TimeoutException:
            logger.warning("vision call timed out after %ss", self._timeout)
            return unrecognized(CvReason.MODEL_UNAVAILABLE)
        except httpx.HTTPError as exc:
            # Deliberately logs the exception TYPE, not the exception, which can carry the request
            # URL and therefore query parameters.
            logger.warning("vision call failed: %s", type(exc).__name__)
            return unrecognized(CvReason.MODEL_UNAVAILABLE)

        if response.status_code != 200:
            logger.warning("vision returned HTTP %s", response.status_code)
            return unrecognized(CvReason.MODEL_UNAVAILABLE)

        return parse_vision_payload(response.text)


def parse_vision_payload(body: str) -> CvResult:
    """Validate a raw model body against the contract, or return UNRECOGNIZED.

    Split out from the client so the endpoint tests can drive every malformed shape through exactly
    the code the real client uses. This is the function that stands between a third party's output
    and an application that calculates insulin doses.
    """
    from pydantic import TypeAdapter, ValidationError

    try:
        payload: Any = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        logger.warning("vision body was not JSON")
        return unrecognized(CvReason.MODEL_OUTPUT_INVALID)

    try:
        return TypeAdapter(CvResult).validate_python(payload)
    except ValidationError as exc:
        # The error COUNT and the field paths are logged; the payload is not, because a model that
        # echoed part of the image or the prompt would otherwise end up in the log.
        logger.warning(
            "vision body failed the contract: %s problem(s) at %s",
            exc.error_count(),
            [".".join(str(p) for p in e["loc"]) for e in exc.errors()[:5]],
        )
        return unrecognized(CvReason.MODEL_OUTPUT_INVALID)
