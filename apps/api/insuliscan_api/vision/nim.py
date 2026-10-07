"""The NVIDIA NIM adapter: turn a JPEG into a chat-completions request, and a reply into our contract.

## Why an adapter was needed at all

`HttpVisionClient` previously POSTed the raw JPEG bytes as the entire request body with the model as a
query parameter. **No chat-completions endpoint accepts that.** It was a plausible-looking placeholder
in code that had never been executed, and it would have failed on the first real call. This module is
what the first real call actually needs.

## Where the responsibility boundary is

```
jpeg -> base64 -> chat-completions request -> POST -> choices[0].message.content (free TEXT)
     -> extract a JSON object from that text -> parse_vision_payload()  <- UNCHANGED
```

**This module never decides whether a response is acceptable.** Its job ends at "here is a JSON
object", and the existing strict validator in `client.py` decides. That split matters: a
vision-language model will return prose, a renamed field, or a 1200 g estimate, and all of those must
keep ending as `UNRECOGNIZED / MODEL_OUTPUT_INVALID` through code that was already tested. An adapter
that started making those judgements would be a second validator, and two validators disagree.

## What I could not verify

The exact request shape "this NIM model documents" is a property of the MODEL, and I have not seen its
page. So there are two shapes, selected by `INSULISCAN_VISION_REQUEST_STYLE`, with the common one as
the default - **not a verified one**. If the first call returns a 400 about the message format, that is
a one-variable change, which is what a first integration call is for.

Run `python -m insuliscan_api.vision.nim --show-request-shape` to print the exact body that would be
sent, key redacted and base64 truncated, and diff it against the documented example yourself. It makes
no outbound call.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import sys
from typing import Any

from ..config import (
    PROMPT_VERSION,
    log_raw_responses,
    max_inline_bytes,
    request_style,
)

logger = logging.getLogger("insuliscan.vision")

#: What the model is asked to produce. One constant, so it is reviewable, diffable and versionable -
#: `PROMPT_VERSION` travels into the log beside every estimate, because two runs with different prompts
#: are not comparable and an evaluation that cannot tell them apart is uninterpretable.
#:
#: FOR CLINICAL REVIEW: this text is what instructs a model about carbohydrate estimation. The ranges
#: it asks for, the instruction to refuse rather than guess, and the hidden-carbohydrate note are all
#: engineering choices in a clinically loaded prompt.
CARB_JSON_PROMPT = """\
You are estimating the carbohydrate content of a meal from one photograph, for a person with diabetes \
who will use it to help decide an insulin dose. A human will review and retype your number before any \
dose is calculated, so an honest refusal is far more useful than a confident guess.

Reply with ONE JSON object and nothing else. No prose, no markdown fence, no explanation.

If you can identify the food and estimate it:
{
  "kind": "ESTIMATE",
  "items": [
    {
      "label": "<short name of the food>",
      "quantity": "<as a person would say it, e.g. '2 rounds', '1 plate'>",
      "carbs": {"low_g": <number>, "central_g": <number>, "high_g": <number>},
      "confidence": <0.0 to 1.0>,
      "basis": "user_count" | "user_household_measure" | "reference_object" | "model_estimate"
    }
  ],
  "total": {"low_g": <number>, "central_g": <number>, "high_g": <number>},
  "confidence": <0.0 to 1.0>,
  "model_version": "<your model name and version>"
}

If you cannot, or are not confident enough to be useful:
{"kind": "UNRECOGNIZED", "reason": "<one of NO_FOOD_DETECTED, TOO_DARK, TOO_BLURRY, PLATE_OBSCURED, \
DISH_NOT_IN_CATALOGUE, MULTIPLE_PLATES>", "model_version": "<your model name and version>"}

or, if you recognise the food but will not stand behind a number:
{"kind": "LOW_CONFIDENCE", "items": [], "reason": "CONFIDENCE_BELOW_THRESHOLD", \
"model_version": "<your model name and version>"}

Rules:
- Every gram value must be between 0 and 400. "total" must equal the sum of the items.
- low_g <= central_g <= high_g. Make the range as wide as your real uncertainty, not narrower. A \
range that is too narrow is worse than one that is too wide, because it will be believed.
- Count what is countable (pieces of bread, spoons) rather than guessing mass, and say so in "basis".
- A photograph cannot show oil used in cooking, sugar stirred into a drink, flour thickening a sauce, \
a filling inside a pastry, or how deep the food is. Where those are plausible, widen the upper bound.
- Do not include anything that is not food. Do not describe the people or the room.
"""


class VisionTransportError(Exception):
    """The call could not be completed. Carries no response body and no key."""


def encode_image(jpeg: bytes) -> str:
    return base64.b64encode(jpeg).decode("ascii")


def build_request_body(jpeg: bytes, model: str, *, style: str | None = None) -> dict[str, Any]:
    """The chat-completions body. Pure, so the shape can be inspected and tested without a network."""
    encoded = encode_image(jpeg)
    data_uri = f"data:image/jpeg;base64,{encoded}"
    chosen = request_style() if style is None else style

    if chosen == "img_tag":
        # The shape some NVIDIA-hosted VLMs use: the image inside the text content.
        content: Any = f'{CARB_JSON_PROMPT}\n<img src="{data_uri}" />'
    else:
        content = [
            {"type": "text", "text": CARB_JSON_PROMPT},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]

    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        # Low temperature: this is an extraction task with a required output shape, not a creative one.
        "temperature": 0.1,
        "top_p": 0.7,
        "max_tokens": 1024,
        "stream": False,
    }


def redact_request(body: dict[str, Any], keep: int = 48) -> dict[str, Any]:
    """The same body with base64 payloads truncated, for printing and logging.

    A request body is a thing people paste into tickets. The image is the private part; everything
    else - model, prompt, parameters - is exactly what wants reviewing.
    """
    def shorten(text: str) -> str:
        marker = "base64,"
        index = text.find(marker)
        if index == -1:
            return text
        head = text[: index + len(marker)]
        payload = text[index + len(marker) :]
        closing = ""
        if payload.endswith('" />'):
            payload, closing = payload[:-4], '" />'
        return f"{head}{payload[:keep]}...[{len(payload)} base64 chars truncated]{closing}"

    clone = json.loads(json.dumps(body))
    for message in clone.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = shorten(content)
        elif isinstance(content, list):
            for part in content:
                url = part.get("image_url", {}).get("url") if isinstance(part, dict) else None
                if isinstance(url, str):
                    part["image_url"]["url"] = shorten(url)
    return clone


def check_inline_size(jpeg: bytes) -> str | None:
    """Returns a problem description when the encoded image is too large to send inline.

    Checked HERE rather than at the vendor: an opaque 413 from someone else's service reads like a bug
    in our code, and the useful form of this failure names the actual size and the ceiling.

    The assets-upload path NVIDIA offers for larger images is deliberately not implemented - that is a
    second integration and should wait until the first one works.
    """
    encoded_length = 4 * ((len(jpeg) + 2) // 3)
    ceiling = max_inline_bytes()
    if encoded_length > ceiling:
        return (
            f"the image is {len(jpeg)} bytes, which is {encoded_length} base64 characters and over the "
            f"{ceiling} inline ceiling. Re-encode it smaller, raise "
            f"INSULISCAN_VISION_MAX_INLINE_BYTES if the model accepts more, or implement the assets "
            f"upload path (not built)."
        )
    return None


def extract_json_object(text: str) -> tuple[str | None, str]:
    """Pull one JSON object out of a model's free-form reply. Returns `(json_text, problem)`.

    Tolerant of exactly two things every model does anyway - wrapping the object in a ```json fence,
    and putting a sentence before it - and tolerant of nothing else. It does NOT repair malformed JSON,
    pick between several objects, or coerce types: that would be guessing at what a model meant about a
    number that contributes to an insulin dose.
    """
    if not text or not text.strip():
        return None, "the model returned an empty message"

    stripped = text.strip()

    # Strip a markdown fence if the whole reply is one.
    if stripped.startswith("```"):
        without_open = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        closing = without_open.rfind("```")
        stripped = (without_open[:closing] if closing != -1 else without_open).strip()

    # Take the outermost {...}. Tracks string state so a brace inside a label does not fool it.
    start = stripped.find("{")
    if start == -1:
        return None, f"no JSON object in the reply (first 120 chars: {stripped[:120]!r})"

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(stripped)):
        char = stripped[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return stripped[start : index + 1], ""
    return None, "the JSON object in the reply is unterminated"


def extract_message_content(payload: Any) -> tuple[str | None, str]:
    """Pull `choices[0].message.content` out of a chat-completions envelope."""
    if not isinstance(payload, dict):
        return None, "the response body is not a JSON object"
    if "error" in payload:
        # Vendor-reported errors carry a message; the KEY is never in it, but the request might be
        # echoed, so only the message field is used.
        error = payload["error"]
        detail = error.get("message") if isinstance(error, dict) else str(error)
        return None, f"the vendor reported an error: {str(detail)[:200]}"
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None, f"no choices in the response (keys: {sorted(payload)[:8]})"
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        return None, "the first choice carries no message"
    content = message.get("content")
    if isinstance(content, list):
        # Some models return content parts even on the way out.
        texts = [p.get("text", "") for p in content if isinstance(p, dict)]
        content = "".join(texts)
    if not isinstance(content, str):
        return None, f"the message content is {type(content).__name__}, not text"
    return content, ""


def response_to_contract_json(raw_body: str) -> tuple[str | None, str]:
    """A raw HTTP body from the model to the JSON text our validator expects.

    Returns `(json_text, problem)`. Every failure path produces a problem string specific enough to act
    on, because "the model did not answer usefully" is the single most likely outcome of a first
    integration and the useless version of that message costs an afternoon.
    """
    if log_raw_responses():
        # Opt-in only. See config.LOG_RAW_ENV for why this is not the default.
        logger.info("vision raw response (%s chars): %s", len(raw_body), raw_body[:4000])

    try:
        envelope = json.loads(raw_body)
    except (json.JSONDecodeError, TypeError):
        return None, f"the response body was not JSON (first 120 chars: {raw_body[:120]!r})"

    content, problem = extract_message_content(envelope)
    if content is None:
        return None, problem

    return extract_json_object(content)


def _demo_jpeg() -> bytes:
    """A tiny structurally valid JPEG, so --show-request-shape needs no file."""
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x5a" * 256 + b"\xff\xd9"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="insuliscan_api.vision.nim",
        description=(
            "Print the exact chat-completions body this adapter would send, so it can be diffed "
            "against the model page. Makes NO outbound call and reads no key."
        ),
    )
    parser.add_argument("--show-request-shape", action="store_true", required=True)
    parser.add_argument("--model", default="<model id from the model page>")
    parser.add_argument("--style", choices=["content_parts", "img_tag"], default=None)
    args = parser.parse_args(argv)

    style = args.style or request_style()
    body = build_request_body(_demo_jpeg(), args.model, style=style)

    print(f"# request style: {style}   prompt version: {PROMPT_VERSION}")
    print("# POST {endpoint}  with  Authorization: Bearer <key redacted - never printed>")
    print("# Content-Type: application/json")
    print()
    print(json.dumps(redact_request(body), indent=2))
    print()
    print("# Compare the message/content shape above against the model page. If it differs, set")
    print(f"#   INSULISCAN_VISION_REQUEST_STYLE=img_tag   (or content_parts)")
    print("# No outbound call was made.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
