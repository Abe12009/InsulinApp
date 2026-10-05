"""The vision endpoint, with a FAKE model for every outcome.

**No real model call happens anywhere in this suite, or anywhere in this repository.** Every variant
below is produced by a fake injected through `app.dependency_overrides`, which is the only reason the
malformed and timeout cases are testable at all.

What this suite can prove: that the contract is enforced, that every failure path reaches manual
entry rather than an error, that the photo is not stored, and that the key does not leak. What it
cannot prove: that a real model ever returns something this contract accepts. That is listed in the
session notes as unverified.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from insuliscan_api.app import DEMO_ACK_ENV, DEMO_ACK_VALUE, MAX_UPLOAD_BYTES, app, get_vision_client
from insuliscan_api.vision.client import KEY_ENV, parse_vision_payload
from insuliscan_api.vision.contract import CvReason, CvResult, unrecognized

from .test_exif import jpeg

PHOTO = jpeg(with_metadata=True)


# ---------------------------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------------------------


class FakeVision:
    """Returns whatever it was constructed with, and records the bytes it was handed."""

    def __init__(self, result: CvResult) -> None:
        self.result = result
        self.received: bytes | None = None

    async def estimate(self, jpeg_bytes: bytes) -> CvResult:
        self.received = jpeg_bytes
        return self.result


class RawVision:
    """Pushes a raw body through the real parser, so malformed shapes exercise shipping code."""

    def __init__(self, body: str) -> None:
        self.body = body

    async def estimate(self, jpeg_bytes: bytes) -> CvResult:
        return parse_vision_payload(self.body)


class TimingOutVision:
    """What `HttpVisionClient` does on a timeout, without needing a network.

    Mirrors the real client's behaviour deliberately: the Protocol forbids raising for a model-side
    problem, so a timeout is an UNRECOGNIZED result and not an exception.
    """

    async def estimate(self, jpeg_bytes: bytes) -> CvResult:
        try:
            raise httpx.ReadTimeout("simulated")
        except httpx.TimeoutException:
            return unrecognized(CvReason.MODEL_UNAVAILABLE)


def valid_estimate_body(**over: object) -> dict[str, object]:
    """A body that satisfies the contract, so each malformed test can break exactly one thing."""
    body: dict[str, object] = {
        "kind": "ESTIMATE",
        "items": [
            {
                "label": "khobz (semolina round)",
                "quantity": "2 rounds",
                "carbs": {"low_g": 40.0, "central_g": 52.0, "high_g": 64.0},
                "confidence": 0.7,
                "basis": "user_count",
            },
            {
                "label": "tagine with potato",
                "quantity": "1 plate",
                "carbs": {"low_g": 25.0, "central_g": 38.0, "high_g": 55.0},
                "confidence": 0.5,
                "basis": "model_estimate",
            },
        ],
        "total": {"low_g": 65.0, "central_g": 90.0, "high_g": 119.0},
        "confidence": 0.6,
        "model_version": "fake-vision-v0",
    }
    body.update(over)
    return body


@pytest.fixture(autouse=True)
def demo_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test but the guard tests runs with the acknowledgement set."""
    monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def post(client: TestClient, *, photo: bytes = PHOTO, icr: float = 10.0):
    return client.post(
        "/v1/estimate-carbs",
        files={"photo": ("meal.jpg", photo, "image/jpeg")},
        data={"icr": str(icr)},
    )


def with_vision(vision: object):
    app.dependency_overrides[get_vision_client] = lambda: vision
    return vision


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------------------------
# The three contract variants
# ---------------------------------------------------------------------------------------------


class TestVariants:
    def test_estimate_is_returned_with_items_and_ranges(self, client: TestClient) -> None:
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        response = post(client)
        assert response.status_code == 200
        body = response.json()
        assert body["kind"] == "ESTIMATE"
        assert len(body["items"]) == 2
        assert body["total"] == {"low_g": 65.0, "central_g": 90.0, "high_g": 119.0}
        assert body["items"][0]["basis"] == "user_count"

    def test_low_confidence_is_returned_with_its_reason(self, client: TestClient) -> None:
        with_vision(
            RawVision(
                json.dumps(
                    {
                        "kind": "LOW_CONFIDENCE",
                        "items": [],
                        "reason": "TOO_DARK",
                        "model_version": "fake-vision-v0",
                    }
                )
            )
        )
        response = post(client)
        assert response.status_code == 200
        assert response.json()["kind"] == "LOW_CONFIDENCE"
        assert response.json()["reason"] == "TOO_DARK"

    def test_unrecognized_is_returned_with_its_reason(self, client: TestClient) -> None:
        with_vision(
            RawVision(
                json.dumps(
                    {
                        "kind": "UNRECOGNIZED",
                        "reason": "NO_FOOD_DETECTED",
                        "model_version": "fake-vision-v0",
                    }
                )
            )
        )
        response = post(client)
        assert response.status_code == 200
        assert response.json()["kind"] == "UNRECOGNIZED"

    def test_no_variant_ever_contains_a_dose(self, client: TestClient) -> None:
        # The endpoint deals in grams only. A units figure in this response would mean the server had
        # started calculating doses, which is the engine's job and nowhere else's.
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        text = post(client).text
        assert "units" not in text.lower()
        assert "dose" not in text.lower()


# ---------------------------------------------------------------------------------------------
# Malformed model output - the reason strict validation exists
# ---------------------------------------------------------------------------------------------


class TestMalformedOutput:
    """Every one of these must become UNRECOGNIZED / MODEL_OUTPUT_INVALID, never a 500.

    A model can return anything. None of it may become a dose, and none of it may surface to the user
    as an error they have to interpret - the fallback is the manual path that always worked.
    """

    @pytest.mark.parametrize(
        ("name", "body"),
        [
            ("not JSON at all", "I see two rounds of khobz and a tagine."),
            ("empty string", ""),
            ("JSON null", "null"),
            ("a bare number", "90"),
            ("a JSON array", "[]"),
            ("no kind field", json.dumps({"items": [], "model_version": "v0"})),
            ("an unknown kind", json.dumps({"kind": "PROBABLY_FINE", "model_version": "v0"})),
            ("missing model_version", json.dumps({"kind": "UNRECOGNIZED", "reason": "TOO_DARK"})),
            ("an unknown reason", json.dumps({"kind": "UNRECOGNIZED", "reason": "CAMERA_WAS_WONKY", "model_version": "v0"})),
        ],
    )
    def test_structurally_wrong_output(self, client: TestClient, name: str, body: str) -> None:
        with_vision(RawVision(body))
        response = post(client)
        assert response.status_code == 200, name
        assert response.json()["kind"] == "UNRECOGNIZED", name
        assert response.json()["reason"] == "MODEL_OUTPUT_INVALID", name

    @pytest.mark.parametrize(
        ("name", "override"),
        [
            ("an extra top-level field", {"sneaky": "value"}),
            ("confidence above 1", {"confidence": 1.4}),
            ("confidence below 0", {"confidence": -0.1}),
            ("no items at all", {"items": []}),
            ("a total above the 400 g ceiling", {"total": {"low_g": 500.0, "central_g": 600.0, "high_g": 700.0}}),
            ("a negative low", {"total": {"low_g": -5.0, "central_g": 90.0, "high_g": 119.0}}),
            ("high below low", {"total": {"low_g": 100.0, "central_g": 90.0, "high_g": 80.0}}),
            ("central outside the band", {"total": {"low_g": 65.0, "central_g": 200.0, "high_g": 119.0}}),
            ("a total that disagrees with its items", {"total": {"low_g": 10.0, "central_g": 20.0, "high_g": 30.0}}),
        ],
    )
    def test_numerically_wrong_output(self, client: TestClient, name: str, override: dict) -> None:
        with_vision(RawVision(json.dumps(valid_estimate_body(**override))))
        response = post(client)
        assert response.status_code == 200, name
        assert response.json()["kind"] == "UNRECOGNIZED", name
        assert response.json()["reason"] == "MODEL_OUTPUT_INVALID", name

    @pytest.mark.parametrize(
        ("name", "item_override"),
        [
            ("an extra field on an item", {"sneaky": 1}),
            ("an unknown basis", {"basis": "vibes"}),
            ("an empty label", {"label": ""}),
            ("a missing quantity", {"quantity": None}),
            ("item carbs over the ceiling", {"carbs": {"low_g": 0.0, "central_g": 10.0, "high_g": 900.0}}),
            ("item confidence out of range", {"confidence": 7}),
        ],
    )
    def test_wrong_output_inside_an_item(self, client: TestClient, name: str, item_override: dict) -> None:
        body = valid_estimate_body()
        items = list(body["items"])  # type: ignore[arg-type]
        items[0] = {**items[0], **item_override}  # type: ignore[index]
        with_vision(RawVision(json.dumps({**body, "items": items})))
        response = post(client)
        assert response.status_code == 200, name
        assert response.json()["reason"] == "MODEL_OUTPUT_INVALID", name

    def test_too_many_items_is_refused(self, client: TestClient) -> None:
        # Per-item acknowledgement means 50 items is 50 taps. That is a malfunction, not an estimate.
        item = valid_estimate_body()["items"][0]  # type: ignore[index]
        many = [item] * 50
        with_vision(RawVision(json.dumps(valid_estimate_body(items=many))))
        assert post(client).json()["reason"] == "MODEL_OUTPUT_INVALID"

    def test_a_valid_body_is_not_rejected_by_accident(self, client: TestClient) -> None:
        # The control for the whole class above: the fixture itself must pass, or every test here
        # would "pass" for the wrong reason.
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        assert post(client).json()["kind"] == "ESTIMATE"


# ---------------------------------------------------------------------------------------------
# Transport failures
# ---------------------------------------------------------------------------------------------


class TestTransportFailures:
    def test_a_timeout_becomes_manual_entry_not_an_error(self, client: TestClient) -> None:
        with_vision(TimingOutVision())
        response = post(client)
        assert response.status_code == 200
        assert response.json()["kind"] == "UNRECOGNIZED"
        assert response.json()["reason"] == "MODEL_UNAVAILABLE"

    def test_an_unconfigured_vision_service_becomes_manual_entry(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The real client with no key configured. Reached without a network because the key check
        # happens before any request is attempted.
        monkeypatch.delenv(KEY_ENV, raising=False)
        monkeypatch.delenv("INSULISCAN_VISION_ENDPOINT", raising=False)
        app.dependency_overrides.clear()
        response = post(client)
        assert response.status_code == 200
        assert response.json()["reason"] == "MODEL_UNAVAILABLE"


# ---------------------------------------------------------------------------------------------
# Request-level rejections
# ---------------------------------------------------------------------------------------------


class TestRequestGuards:
    def test_a_non_jpeg_is_refused(self, client: TestClient) -> None:
        with_vision(FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED)))
        response = post(client, photo=b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        assert response.status_code == 415

    def test_a_malformed_jpeg_is_refused_rather_than_forwarded(self, client: TestClient) -> None:
        # If the structure cannot be walked, the metadata cannot be shown to be gone.
        fake = FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED))
        with_vision(fake)
        response = post(client, photo=b"\xff\xd8\xff\xe1\xff\xff" + b"\x00" * 4)
        assert response.status_code == 415
        assert fake.received is None, "a file that could not be stripped must not reach the model"

    def test_an_oversized_upload_is_refused(self, client: TestClient) -> None:
        fake = FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED))
        with_vision(fake)
        huge = PHOTO + b"\x00" * (MAX_UPLOAD_BYTES + 1)
        response = post(client, photo=huge)
        assert response.status_code == 413
        assert fake.received is None

    def test_a_missing_icr_is_a_validation_error(self, client: TestClient) -> None:
        with_vision(FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED)))
        response = client.post("/v1/estimate-carbs", files={"photo": ("m.jpg", PHOTO, "image/jpeg")})
        assert response.status_code == 422


# ---------------------------------------------------------------------------------------------
# Privacy guarantees
# ---------------------------------------------------------------------------------------------


class TestPrivacy:
    def test_the_model_receives_stripped_bytes(self, client: TestClient) -> None:
        fake = FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED))
        with_vision(fake)
        post(client)
        assert fake.received is not None
        assert b"GPSLatitude" in PHOTO, "fixture should carry GPS"
        assert b"GPSLatitude" not in fake.received
        assert b"Exif" not in fake.received

    def test_the_api_key_never_appears_in_a_response(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secret = "sk-test-DO-NOT-LEAK-123456"
        monkeypatch.setenv(KEY_ENV, secret)
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        assert secret not in post(client).text
        assert secret not in client.get("/health").text

    def test_the_api_key_never_appears_in_a_log_line(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        secret = "sk-test-DO-NOT-LEAK-123456"
        monkeypatch.setenv(KEY_ENV, secret)
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        with caplog.at_level(logging.DEBUG):
            post(client)
        assert secret not in caplog.text

    def test_the_photo_bytes_are_never_logged(
        self, client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        with caplog.at_level(logging.DEBUG):
            post(client)
        assert "GPSLatitude" not in caplog.text
        # A digest is logged instead, so a report can be correlated without keeping the image.
        assert "photo_sha256_16" in caplog.text

    def test_the_estimate_is_logged(self, client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        with caplog.at_level(logging.INFO):
            post(client, icr=10.0)
        assert "total_central_g" in caplog.text
        assert "khobz" in caplog.text
        # The band expressed in units, which is why the endpoint accepts icr at all.
        assert "band_units_at_icr" in caplog.text


# ---------------------------------------------------------------------------------------------
# The demo guard
# ---------------------------------------------------------------------------------------------


class TestDemoGuard:
    def test_without_the_acknowledgement_the_endpoint_refuses(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(DEMO_ACK_ENV, raising=False)
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        response = post(client)
        assert response.status_code == 503
        assert "data-protection" in response.json()["detail"]

    def test_a_wrong_acknowledgement_value_also_refuses(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(DEMO_ACK_ENV, "yes")
        with_vision(RawVision(json.dumps(valid_estimate_body())))
        assert post(client).status_code == 503

    def test_the_guard_runs_before_the_photo_is_read(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(DEMO_ACK_ENV, raising=False)
        fake = FakeVision(unrecognized(CvReason.NO_FOOD_DETECTED))
        with_vision(fake)
        post(client)
        assert fake.received is None

    def test_health_reports_the_guard_without_revealing_the_key(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(KEY_ENV, "sk-secret")
        body = client.get("/health").json()
        assert body["vision_demo_ack"] is True
        assert body["vision_configured"] is True
        assert "sk-secret" not in json.dumps(body)
