"""The NIM adapter: request shape, reply extraction, the size guard, and every failure path.

No outbound call is made anywhere in this file. The transport is `httpx.MockTransport`, so the REAL
client code runs against a fake socket rather than against a mock of itself. That matters here more
than usual: `HttpVisionClient` has never been executed against a real endpoint, so these tests are
the only thing standing behind it.

The load-bearing test is `test_a_model_that_ignores_the_schema_still_ends_as_invalid`: the adapter's
only job is to produce a JSON object, and the EXISTING validator decides whether it is acceptable. If
that boundary ever moves, this file should fail.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import httpx
import pytest

from insuliscan_api.config import (
    DEMO_ACK_ENV,
    DEMO_ACK_VALUE,
    ENDPOINT_ENV,
    KEY_ENV,
    LEGACY_KEY_ENV,
    LOG_RAW_ENV,
    MAX_INLINE_BYTES_ENV,
    MODEL_ENV,
    PROMPT_VERSION,
    REQUEST_STYLE_ENV,
)
from insuliscan_api.vision.client import HttpVisionClient
from insuliscan_api.vision.nim import (
    CARB_JSON_PROMPT,
    build_request_body,
    check_inline_size,
    extract_json_object,
    extract_message_content,
    redact_request,
    response_to_contract_json,
)

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x5a" * 200 + b"\xff\xd9"
FAKE_KEY = "nvapi-TESTKEY-must-never-be-logged-0123456789abcdef"
ENDPOINT = "https://example.invalid/v1/chat/completions"
MODEL = "meta/llama-3.2-11b-vision-instruct"

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A complete, FAKE vision configuration, so no test here can read a real key or endpoint."""
    for name in (LEGACY_KEY_ENV, REQUEST_STYLE_ENV, MAX_INLINE_BYTES_ENV, LOG_RAW_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    monkeypatch.setenv(ENDPOINT_ENV, ENDPOINT)
    monkeypatch.setenv(MODEL_ENV, MODEL)
    monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)


@pytest.fixture
def call(monkeypatch: pytest.MonkeyPatch) -> Callable[..., object]:
    """Run the real `HttpVisionClient` against a fake socket.

    Patches `httpx.AsyncClient` rather than the client's own method, so what runs is the actual
    request building, status handling and extraction path - not a stand-in for it.
    """
    original = httpx.AsyncClient
    chosen: dict[str, Handler] = {}

    class Patched(original):  # type: ignore[misc,valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            kwargs["transport"] = httpx.MockTransport(lambda request: chosen["handler"](request))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", Patched)

    async def run(handler: Handler, jpeg: bytes = JPEG):  # noqa: ANN202 - returns (CvResult, str)
        chosen["handler"] = handler
        return await HttpVisionClient().estimate_with_raw(jpeg)

    return run


def contract_body(**over: object) -> dict[str, object]:
    body: dict[str, object] = {
        "kind": "ESTIMATE",
        "items": [
            {
                "label": "khobz",
                "quantity": "2 rounds",
                "carbs": {"low_g": 40.0, "central_g": 52.0, "high_g": 64.0},
                "confidence": 0.7,
                "basis": "user_count",
            }
        ],
        "total": {"low_g": 40.0, "central_g": 52.0, "high_g": 64.0},
        "confidence": 0.7,
        "model_version": "llama-3.2-11b-vision",
    }
    body.update(over)
    return body


def envelope(content: object) -> str:
    """A chat-completions response carrying `content` as the model's reply."""
    return json.dumps(
        {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]}
    )


def replies(text: str) -> Handler:
    return lambda request: httpx.Response(200, text=envelope(text))


# ---------------------------------------------------------------------------------------------
# The request shape - the part I could not verify without the model page
# ---------------------------------------------------------------------------------------------


class TestRequestShape:
    def test_content_parts_is_the_default(self) -> None:
        body = build_request_body(JPEG, MODEL)
        content = body["messages"][0]["content"]  # type: ignore[index]
        assert isinstance(content, list)
        assert content[0]["type"] == "text"
        assert content[1]["type"] == "image_url"
        assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert body["model"] == MODEL

    def test_the_img_tag_style_embeds_the_image_in_the_text(self) -> None:
        content = build_request_body(JPEG, MODEL, style="img_tag")["messages"][0]["content"]  # type: ignore[index]
        assert isinstance(content, str)
        assert '<img src="data:image/jpeg;base64,' in content
        assert content.endswith('" />')

    def test_the_style_is_switchable_by_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The point: a wrong guess about this model's shape is one variable, not a code change.
        monkeypatch.setenv(REQUEST_STYLE_ENV, "img_tag")
        assert isinstance(build_request_body(JPEG, MODEL)["messages"][0]["content"], str)  # type: ignore[index]
        monkeypatch.setenv(REQUEST_STYLE_ENV, "content_parts")
        assert isinstance(build_request_body(JPEG, MODEL)["messages"][0]["content"], list)  # type: ignore[index]

    def test_an_unknown_style_falls_back_loudly(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(REQUEST_STYLE_ENV, "interpretive-dance")
        with caplog.at_level(logging.WARNING):
            body = build_request_body(JPEG, MODEL)
        assert isinstance(body["messages"][0]["content"], list)  # type: ignore[index]
        assert "interpretive-dance" in caplog.text

    def test_the_prompt_demands_the_contract(self) -> None:
        # If the prompt stops asking for our exact shape, every reply becomes MODEL_OUTPUT_INVALID.
        for required in ('"kind": "ESTIMATE"', '"low_g"', '"basis"', "UNRECOGNIZED", "LOW_CONFIDENCE"):
            assert required in CARB_JSON_PROMPT, required
        # And it must ask for an honest refusal rather than a confident guess.
        assert "honest refusal" in CARB_JSON_PROMPT
        assert "between 0 and 400" in CARB_JSON_PROMPT

    def test_the_prompt_warns_about_what_a_photograph_cannot_show(self) -> None:
        for blind in ("oil used in cooking", "sugar stirred", "thickening", "filling", "how deep"):
            assert blind in CARB_JSON_PROMPT, blind

    def test_the_temperature_is_low_because_this_is_extraction(self) -> None:
        body = build_request_body(JPEG, MODEL)
        assert body["temperature"] <= 0.2
        assert body["stream"] is False

    def test_the_key_is_never_in_the_body(self) -> None:
        # It belongs in a header. A body gets logged and pasted far more often than a header does.
        assert FAKE_KEY not in json.dumps(build_request_body(JPEG, MODEL))


class TestRedaction:
    def test_base64_is_truncated_for_printing(self) -> None:
        redacted = json.dumps(redact_request(build_request_body(JPEG, MODEL)))
        assert "base64 chars truncated" in redacted
        # The prompt survives, because that is the part worth reviewing.
        assert "carbohydrate content of a meal" in redacted

    def test_redaction_works_for_the_img_tag_style_too(self) -> None:
        redacted = json.dumps(redact_request(build_request_body(JPEG, MODEL, style="img_tag")))
        assert "base64 chars truncated" in redacted
        assert '" />' in redacted

    def test_redaction_shrinks_the_body_substantially(self) -> None:
        body = build_request_body(JPEG, MODEL)
        assert len(json.dumps(redact_request(body))) < len(json.dumps(body))

    def test_a_body_with_no_image_survives_redaction(self) -> None:
        assert redact_request({"messages": [{"content": "no image here"}]}) == {
            "messages": [{"content": "no image here"}]
        }


# ---------------------------------------------------------------------------------------------
# The inline size guard
# ---------------------------------------------------------------------------------------------


class TestSizeGuard:
    def test_a_normal_photo_passes(self) -> None:
        assert check_inline_size(JPEG) is None

    def test_an_oversized_photo_is_refused_with_its_actual_size(self) -> None:
        problem = check_inline_size(b"\xff\xd8" + b"\x00" * 200_000)
        assert problem is not None
        assert "200002 bytes" in problem
        assert "180000 inline ceiling" in problem
        # It says what to do, including that the upload path is deliberately not built.
        assert "not built" in problem

    def test_the_ceiling_is_configurable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(MAX_INLINE_BYTES_ENV, "100")
        assert check_inline_size(JPEG) is not None
        monkeypatch.setenv(MAX_INLINE_BYTES_ENV, "10000000")
        assert check_inline_size(JPEG) is None

    @pytest.mark.parametrize("nonsense", ["not-a-number", "", "0", "-5"])
    def test_a_nonsense_ceiling_falls_back_to_the_default(
        self, monkeypatch: pytest.MonkeyPatch, nonsense: str
    ) -> None:
        monkeypatch.setenv(MAX_INLINE_BYTES_ENV, nonsense)
        assert check_inline_size(JPEG) is None

    @pytest.mark.asyncio
    async def test_an_oversized_photo_is_never_sent(self, call) -> None:
        sent: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, text=envelope(json.dumps(contract_body())))

        result, _ = await call(handler, jpeg=b"\xff\xd8" + b"\x00" * 300_000)
        assert result.kind == "UNRECOGNIZED"
        assert result.reason == "MODEL_UNAVAILABLE"
        assert sent == [], "an oversized image must not reach the vendor"


# ---------------------------------------------------------------------------------------------
# Getting a JSON object out of a model's prose
# ---------------------------------------------------------------------------------------------


class TestExtraction:
    def test_a_bare_json_object(self) -> None:
        extracted, problem = extract_json_object(json.dumps(contract_body()))
        assert problem == ""
        assert json.loads(extracted) == contract_body()

    def test_a_markdown_fence(self) -> None:
        # What models do regardless of being told not to.
        extracted, problem = extract_json_object(f"```json\n{json.dumps(contract_body())}\n```")
        assert problem == ""
        assert json.loads(extracted)["kind"] == "ESTIMATE"

    def test_a_fence_with_no_language_tag(self) -> None:
        extracted, _ = extract_json_object(f"```\n{json.dumps(contract_body())}\n```")
        assert json.loads(extracted)["kind"] == "ESTIMATE"

    def test_a_sentence_before_the_object(self) -> None:
        extracted, problem = extract_json_object(
            f"Here is my estimate for the meal.\n{json.dumps(contract_body())}"
        )
        assert problem == ""
        assert json.loads(extracted)["kind"] == "ESTIMATE"

    def test_a_sentence_after_the_object(self) -> None:
        extracted, _ = extract_json_object(f"{json.dumps(contract_body())}\nI hope that helps!")
        assert json.loads(extracted)["kind"] == "ESTIMATE"

    def test_a_brace_inside_a_string_does_not_fool_it(self) -> None:
        body = contract_body()
        body["items"][0]["label"] = "khobz {with a brace}"  # type: ignore[index]
        extracted, problem = extract_json_object(json.dumps(body))
        assert problem == ""
        assert json.loads(extracted)["items"][0]["label"] == "khobz {with a brace}"

    def test_an_escaped_quote_does_not_fool_it(self) -> None:
        body = contract_body()
        body["items"][0]["label"] = 'khobz "the round one"'  # type: ignore[index]
        extracted, problem = extract_json_object(json.dumps(body))
        assert problem == ""
        assert '"the round one"' in json.loads(extracted)["items"][0]["label"]

    @pytest.mark.parametrize(
        ("case", "text", "fragment"),
        [
            ("empty", "", "empty"),
            ("whitespace only", "   \n  ", "empty"),
            ("pure prose", "I can see two rounds of khobz and a tagine.", "no JSON object"),
            ("an unterminated object", '{"kind": "ESTIMATE", "items": [', "unterminated"),
            ("an unterminated string", '{"label": "khobz', "unterminated"),
        ],
    )
    def test_what_it_refuses(self, case: str, text: str, fragment: str) -> None:
        extracted, problem = extract_json_object(text)
        assert extracted is None, case
        assert fragment in problem, case

    def test_it_does_not_repair_malformed_json(self) -> None:
        # Extraction returns the text; the VALIDATOR rejects it. Repairing would mean guessing at what
        # a model meant about a number that contributes to an insulin dose.
        extracted, problem = extract_json_object('{"kind": "ESTIMATE", trailing-garbage}')
        assert problem == ""
        assert extracted is not None
        with pytest.raises(json.JSONDecodeError):
            json.loads(extracted)


class TestEnvelope:
    def test_the_normal_shape(self) -> None:
        content, problem = extract_message_content(json.loads(envelope("hello")))
        assert (content, problem) == ("hello", "")

    def test_content_parts_on_the_way_out(self) -> None:
        payload = {
            "choices": [{"message": {"content": [{"type": "text", "text": "a"}, {"text": "b"}]}}]
        }
        content, problem = extract_message_content(payload)
        assert (content, problem) == ("ab", "")

    def test_a_vendor_error_is_named(self) -> None:
        content, problem = extract_message_content(
            {"error": {"message": "model not found: typo/model", "code": 404}}
        )
        assert content is None
        # The likeliest first-call failure, and the vendor's message is the actionable part of it.
        assert "model not found" in problem

    def test_a_vendor_error_that_is_not_an_object(self) -> None:
        content, problem = extract_message_content({"error": "rate limited"})
        assert content is None
        assert "rate limited" in problem

    @pytest.mark.parametrize(
        ("case", "payload", "fragment"),
        [
            ("not an object", ["choices"], "not a JSON object"),
            ("no choices", {"id": "x"}, "no choices"),
            ("empty choices", {"choices": []}, "no choices"),
            ("no message", {"choices": [{"index": 0}]}, "no message"),
            ("content is not text", {"choices": [{"message": {"content": 42}}]}, "not text"),
            ("content is absent", {"choices": [{"message": {"role": "assistant"}}]}, "not text"),
        ],
    )
    def test_what_it_refuses(self, case: str, payload: object, fragment: str) -> None:
        content, problem = extract_message_content(payload)
        assert content is None, case
        assert fragment in problem, case


class TestRawToContract:
    def test_the_happy_path(self) -> None:
        text, problem = response_to_contract_json(envelope(json.dumps(contract_body())))
        assert problem == ""
        assert json.loads(text)["kind"] == "ESTIMATE"

    def test_a_non_json_http_body(self) -> None:
        text, problem = response_to_contract_json("<html>502 Bad Gateway</html>")
        assert text is None
        assert "not JSON" in problem

    def test_the_raw_body_is_not_logged_by_default(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.DEBUG):
            response_to_contract_json(envelope("a secret-looking reply"))
        assert "secret-looking" not in caplog.text

    def test_the_raw_body_is_logged_when_explicitly_opted_in(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(LOG_RAW_ENV, "1")
        with caplog.at_level(logging.INFO):
            response_to_contract_json(envelope("a diagnostic reply"))
        assert "a diagnostic reply" in caplog.text


# ---------------------------------------------------------------------------------------------
# End to end through the real client, against a fake socket
# ---------------------------------------------------------------------------------------------


class TestThroughTheClient:
    @pytest.mark.asyncio
    async def test_a_good_reply_becomes_an_estimate(self, call) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            # The key is in the header, where it belongs, and nowhere else.
            assert request.headers["Authorization"] == f"Bearer {FAKE_KEY}"
            assert FAKE_KEY not in request.content.decode()
            assert FAKE_KEY not in str(request.url)
            assert json.loads(request.content)["model"] == MODEL
            return httpx.Response(200, text=envelope(json.dumps(contract_body())))

        result, raw = await call(handler)
        assert result.kind == "ESTIMATE"
        assert result.total.central_g == 52.0
        assert raw != ""

    @pytest.mark.asyncio
    async def test_a_model_that_ignores_the_schema_still_ends_as_invalid(self, call) -> None:
        # THE boundary test. The adapter extracts; the UNCHANGED validator judges. A model that
        # answers in prose must not produce an estimate.
        result, raw = await call(replies("Looks like about 90 grams of carbs to me!"))
        assert result.kind == "UNRECOGNIZED"
        assert result.reason == "MODEL_OUTPUT_INVALID"
        assert "90 grams" in raw

    @pytest.mark.asyncio
    async def test_a_reply_over_the_carb_ceiling_is_refused_by_the_validator(self, call) -> None:
        over = contract_body(total={"low_g": 900.0, "central_g": 1000.0, "high_g": 1200.0})
        result, _ = await call(replies(json.dumps(over)))
        assert result.reason == "MODEL_OUTPUT_INVALID"

    @pytest.mark.asyncio
    async def test_a_renamed_field_is_refused_by_the_validator(self, call) -> None:
        # extra='forbid' is what stops `centerG` becoming a silent default.
        body = contract_body()
        body["items"][0]["carbs"] = {"low_g": 40.0, "centerG": 52.0, "high_g": 64.0}  # type: ignore[index]
        result, _ = await call(replies(json.dumps(body)))
        assert result.reason == "MODEL_OUTPUT_INVALID"

    @pytest.mark.asyncio
    async def test_a_fenced_reply_still_validates(self, call) -> None:
        result, _ = await call(replies(f"```json\n{json.dumps(contract_body())}\n```"))
        assert result.kind == "ESTIMATE"

    @pytest.mark.asyncio
    async def test_a_model_refusal_is_honoured_rather_than_overridden(self, call) -> None:
        refusal = {"kind": "UNRECOGNIZED", "reason": "TOO_DARK", "model_version": "v1"}
        result, _ = await call(replies(json.dumps(refusal)))
        assert result.kind == "UNRECOGNIZED"
        assert result.reason == "TOO_DARK"

    @pytest.mark.asyncio
    async def test_a_low_confidence_reply_is_honoured(self, call) -> None:
        low = {
            "kind": "LOW_CONFIDENCE",
            "items": [],
            "reason": "CONFIDENCE_BELOW_THRESHOLD",
            "model_version": "v1",
        }
        result, _ = await call(replies(json.dumps(low)))
        assert result.kind == "LOW_CONFIDENCE"

    @pytest.mark.asyncio
    async def test_an_http_error_body_is_surfaced_in_the_log_and_the_raw(
        self, call, caplog: pytest.LogCaptureFixture
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text='{"error":{"message":"model not found: typo/model"}}')

        with caplog.at_level(logging.WARNING):
            result, raw = await call(handler)
        assert result.kind == "UNRECOGNIZED"
        # A wrong model id is the likeliest first-call failure, and the body is what says so.
        assert "model not found" in caplog.text
        assert "model not found" in raw
        assert FAKE_KEY not in caplog.text

    @pytest.mark.asyncio
    async def test_a_400_about_the_message_format_reaches_the_log(
        self, call, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The specific failure INSULISCAN_VISION_REQUEST_STYLE exists to fix, so it must be readable.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text='{"detail":"invalid message content: expected string"}')

        with caplog.at_level(logging.WARNING):
            result, _ = await call(handler)
        assert result.reason == "MODEL_UNAVAILABLE"
        assert "invalid message content" in caplog.text

    @pytest.mark.asyncio
    async def test_a_timeout(self, call) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("too slow", request=request)

        result, raw = await call(handler)
        assert result.reason == "MODEL_UNAVAILABLE"
        assert raw == ""

    @pytest.mark.asyncio
    async def test_a_connection_failure(self, call) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        result, _ = await call(handler)
        assert result.reason == "MODEL_UNAVAILABLE"

    @pytest.mark.asyncio
    async def test_a_missing_model_id_is_refused_before_any_call(
        self, call, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.delenv(MODEL_ENV, raising=False)
        sent: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, text=envelope(json.dumps(contract_body())))

        with caplog.at_level(logging.WARNING):
            result, _ = await call(handler)
        assert result.reason == "MODEL_UNAVAILABLE"
        assert sent == []
        assert MODEL_ENV in caplog.text

    @pytest.mark.asyncio
    async def test_a_missing_endpoint_is_refused_before_any_call(
        self, call, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(ENDPOINT_ENV, raising=False)
        sent: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, text=envelope(json.dumps(contract_body())))

        result, _ = await call(handler)
        assert result.reason == "MODEL_UNAVAILABLE"
        assert sent == []

    @pytest.mark.asyncio
    async def test_the_prompt_version_is_logged_with_every_request(
        self, call, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A change of prompt is a change of system: two runs with different prompts are not comparable.
        with caplog.at_level(logging.INFO):
            await call(replies(json.dumps(contract_body())))
        assert PROMPT_VERSION in caplog.text
        assert MODEL in caplog.text

    @pytest.mark.asyncio
    async def test_estimate_discards_the_raw_body(self, call) -> None:
        # `estimate` is what the endpoint calls, and the raw body must never reach the app.
        await call(replies(json.dumps(contract_body())))  # installs the patched transport
        result = await HttpVisionClient().estimate(JPEG)
        assert result.kind == "ESTIMATE"
        assert not hasattr(result, "raw")
