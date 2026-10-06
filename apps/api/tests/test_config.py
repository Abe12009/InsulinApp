"""Configuration loading, placeholder detection, and the rule that the key is never printed.

The key-leak tests are the point of this file. They use a distinctive fake key and assert it appears
in no log record, no response body, no repr and no exception, because a credential's usual escape route
is a log line somebody pastes into a ticket.

No real key is used here and no outbound call is made.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from insuliscan_api.app import app, get_vision_client
from insuliscan_api.config import (
    DEMO_ACK_ENV,
    DEMO_ACK_VALUE,
    ENDPOINT_ENV,
    KEY_ENV,
    LEGACY_KEY_ENV,
    MIN_KEY_LENGTH,
    configure,
    is_placeholder,
    load_env_file,
    log_startup_configuration,
    read_vision_config,
    redact,
)
from insuliscan_api.vision.client import read_key
from insuliscan_api.vision.contract import CvReason, unrecognized

#: Distinctive enough that a substring search for it cannot match by accident.
FAKE_KEY = "nvapi-TESTKEY-must-never-be-logged-0123456789abcdef"

ALL_VARS = (KEY_ENV, LEGACY_KEY_ENV, ENDPOINT_ENV, DEMO_ACK_ENV, "INSULISCAN_VISION_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test from an environment with none of these set.

    Without this, a developer's own exported key would make these tests pass or fail for reasons that
    have nothing to do with the code.
    """
    for name in ALL_VARS:
        monkeypatch.delenv(name, raising=False)


def write_env(tmp_path: Path, body: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------------------------
# .env parsing
# ---------------------------------------------------------------------------------------------


class TestEnvFile:
    def test_both_variables_are_loaded(self, tmp_path: Path) -> None:
        path = write_env(tmp_path, f"{KEY_ENV}={FAKE_KEY}\n{DEMO_ACK_ENV}={DEMO_ACK_VALUE}\n")
        loaded = load_env_file(path)
        assert sorted(loaded) == sorted([KEY_ENV, DEMO_ACK_ENV])
        config = read_vision_config()
        assert config.key_present is True
        assert config.demo_ack_given is True

    def test_it_returns_names_and_never_values(self, tmp_path: Path) -> None:
        # The return value gets logged, so it must not carry the secret.
        path = write_env(tmp_path, f"{KEY_ENV}={FAKE_KEY}\n")
        loaded = load_env_file(path)
        assert loaded == [KEY_ENV]
        assert FAKE_KEY not in str(loaded)

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            (f"{KEY_ENV}={FAKE_KEY}", FAKE_KEY),
            (f'{KEY_ENV}="{FAKE_KEY}"', FAKE_KEY),
            (f"{KEY_ENV}='{FAKE_KEY}'", FAKE_KEY),
            (f"export {KEY_ENV}={FAKE_KEY}", FAKE_KEY),
            (f"  {KEY_ENV} = {FAKE_KEY}  ", FAKE_KEY),
        ],
    )
    def test_the_shapes_a_real_env_file_contains(self, tmp_path: Path, body: str, expected: str) -> None:
        load_env_file(write_env(tmp_path, body + "\n"))
        assert read_key() == expected

    def test_comments_and_blank_lines_are_skipped(self, tmp_path: Path) -> None:
        body = f"# a comment\n\n   \n{KEY_ENV}={FAKE_KEY}\n# {DEMO_ACK_ENV}=commented-out\n"
        loaded = load_env_file(write_env(tmp_path, body))
        assert loaded == [KEY_ENV]
        assert read_vision_config().demo_ack_given is False

    def test_an_existing_environment_variable_wins(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An explicit export, or a value injected by CI, must not be replaced by a file on disk.
        monkeypatch.setenv(KEY_ENV, "from-the-shell-0123456789")
        load_env_file(write_env(tmp_path, f"{KEY_ENV}={FAKE_KEY}\n"))
        assert read_key() == "from-the-shell-0123456789"

    def test_override_is_available_for_when_that_is_what_you_want(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(KEY_ENV, "from-the-shell-0123456789")
        load_env_file(write_env(tmp_path, f"{KEY_ENV}={FAKE_KEY}\n"), override=True)
        assert read_key() == FAKE_KEY

    def test_a_missing_file_is_not_an_error(self, tmp_path: Path) -> None:
        # The normal state of a fresh checkout: no .env, everything from the ambient environment.
        assert load_env_file(tmp_path / "absent.env") == []

    def test_a_line_with_no_equals_is_ignored_rather_than_crashing(self, tmp_path: Path) -> None:
        loaded = load_env_file(write_env(tmp_path, f"garbage line\n{KEY_ENV}={FAKE_KEY}\n"))
        assert loaded == [KEY_ENV]

    def test_configure_loads_before_it_reads(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        # The footgun this function exists to remove: reading before loading silently reports
        # everything absent, and argument evaluation order makes that easy to write by accident.
        monkeypatch.setattr("insuliscan_api.config.ENV_FILE", write_env(tmp_path, f"{KEY_ENV}={FAKE_KEY}\n"))
        config, loaded = configure()
        assert loaded == [KEY_ENV]
        assert config.key_present is True


# ---------------------------------------------------------------------------------------------
# The key is never printed
# ---------------------------------------------------------------------------------------------


class TestTheKeyNeverLeaks:
    def test_redact_describes_without_disclosing(self) -> None:
        described = redact(FAKE_KEY)
        assert FAKE_KEY not in described
        assert str(len(FAKE_KEY)) in described
        # The last four characters are enough to tell two keys apart, and are not the key.
        assert described.endswith("cdef)")

    def test_redact_handles_absence(self) -> None:
        assert redact(None) == "absent"
        assert redact("") == "absent"

    def test_the_config_object_holds_no_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        config = read_vision_config()
        assert FAKE_KEY not in repr(config)
        assert FAKE_KEY not in str(config)
        assert FAKE_KEY not in json.dumps(config.__dict__)
        assert all(FAKE_KEY not in problem for problem in config.problems)

    def test_the_startup_log_never_contains_the_key(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        monkeypatch.setenv(ENDPOINT_ENV, "https://example.invalid/v1/chat")
        with caplog.at_level(logging.DEBUG):
            log_startup_configuration(read_vision_config(), [KEY_ENV, DEMO_ACK_ENV])
        assert FAKE_KEY not in caplog.text
        # ...and it did say something useful.
        assert "ends ...cdef" in caplog.text
        assert "ENABLED" in caplog.text

    def test_the_startup_log_names_variables_not_values(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        with caplog.at_level(logging.DEBUG):
            log_startup_configuration(read_vision_config(), [KEY_ENV, DEMO_ACK_ENV])
        assert KEY_ENV in caplog.text
        assert FAKE_KEY not in caplog.text

    def test_health_never_returns_the_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        body = TestClient(app).get("/health")
        assert FAKE_KEY not in body.text
        assert body.json()["vision_configured"] is True
        # Not even the redaction: /health is the endpoint most likely to be exposed.
        assert "cdef" not in body.text

    def test_the_estimate_endpoint_never_returns_the_key(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)

        class Fake:
            async def estimate(self, jpeg: bytes):
                return unrecognized(CvReason.NO_FOOD_DETECTED)

        app.dependency_overrides[get_vision_client] = lambda: Fake()
        try:
            from .test_exif import jpeg as make_jpeg

            with caplog.at_level(logging.DEBUG):
                response = TestClient(app).post(
                    "/v1/estimate-carbs",
                    files={"photo": ("m.jpg", make_jpeg(with_metadata=True), "image/jpeg")},
                    data={"icr": "10"},
                )
            assert FAKE_KEY not in response.text
            assert FAKE_KEY not in caplog.text
        finally:
            app.dependency_overrides.clear()


# ---------------------------------------------------------------------------------------------
# Placeholder detection
# ---------------------------------------------------------------------------------------------


class TestPlaceholders:
    @pytest.mark.parametrize(
        "value",
        ["your-key-here", "YOUR-KEY-HERE", "replace_me", "REPLACE_ME", "changeme", "todo",
         "nvapi-xxxxxxxx", "placeholder", "none", "unset", "short", "x" * (MIN_KEY_LENGTH - 1)],
    )
    def test_these_are_placeholders(self, value: str) -> None:
        assert is_placeholder(value) is True

    @pytest.mark.parametrize("value", [FAKE_KEY, "x" * MIN_KEY_LENGTH, "nvapi-" + "a" * 40])
    def test_these_are_not(self, value: str) -> None:
        assert is_placeholder(value) is False

    def test_a_placeholder_is_reported_as_one_rather_than_as_a_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(KEY_ENV, "your-key-here")
        config = read_vision_config()
        assert config.key_present is True
        assert config.key_is_placeholder is True
        assert config.usable is False
        assert "PLACEHOLDER" in config.key_redacted

    def test_the_placeholder_message_says_what_to_do(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, "your-key-here")
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        monkeypatch.setenv(ENDPOINT_ENV, "https://example.invalid")
        (problem,) = read_vision_config().problems
        assert "still a placeholder" in problem
        assert "apps/api/.env" in problem
        # And it explains WHY silence would otherwise be the symptom.
        assert "fall back to manual entry" in problem

    def test_a_placeholder_key_fails_the_endpoint_with_that_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The behaviour that matters: a placeholder is not sent to the vendor and does not become a
        # silent fallback. It is a 503 with a sentence.
        monkeypatch.setenv(KEY_ENV, "your-key-here")
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)

        class Fake:
            called = False

            async def estimate(self, jpeg: bytes):
                Fake.called = True
                return unrecognized(CvReason.NO_FOOD_DETECTED)

        app.dependency_overrides[get_vision_client] = lambda: Fake()
        try:
            from .test_exif import jpeg as make_jpeg

            response = TestClient(app).post(
                "/v1/estimate-carbs",
                files={"photo": ("m.jpg", make_jpeg(with_metadata=False), "image/jpeg")},
                data={"icr": "10"},
            )
            assert response.status_code == 503
            assert "still a placeholder" in response.json()["detail"]
            assert Fake.called is False, "a placeholder key must not reach the vendor"
        finally:
            app.dependency_overrides.clear()

    def test_health_reports_the_placeholder_state(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, "your-key-here")
        assert TestClient(app).get("/health").json()["vision_key_is_placeholder"] is True
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        assert TestClient(app).get("/health").json()["vision_key_is_placeholder"] is False


# ---------------------------------------------------------------------------------------------
# Which variable name wins
# ---------------------------------------------------------------------------------------------


class TestKeyNames:
    def test_the_nvidia_name_is_canonical(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(LEGACY_KEY_ENV, "legacy-value-0123456789")
        assert read_key() == FAKE_KEY
        assert read_vision_config().key_source == KEY_ENV

    def test_the_legacy_name_still_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # So an existing shell export does not stop working the day the name changed.
        monkeypatch.setenv(LEGACY_KEY_ENV, FAKE_KEY)
        assert read_key() == FAKE_KEY
        assert read_vision_config().key_source == LEGACY_KEY_ENV

    def test_neither_set_means_no_key(self) -> None:
        assert read_key() is None
        config = read_vision_config()
        assert config.key_present is False
        assert config.usable is False
        assert any("is not set" in p for p in config.problems)


# ---------------------------------------------------------------------------------------------
# usable
# ---------------------------------------------------------------------------------------------


class TestUsable:
    def test_everything_set_is_usable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        monkeypatch.setenv(ENDPOINT_ENV, "https://example.invalid")
        config = read_vision_config()
        assert config.usable is True
        assert config.problems == []

    @pytest.mark.parametrize("missing", [KEY_ENV, DEMO_ACK_ENV, ENDPOINT_ENV])
    def test_any_one_missing_makes_it_unusable(
        self, monkeypatch: pytest.MonkeyPatch, missing: str
    ) -> None:
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        monkeypatch.setenv(ENDPOINT_ENV, "https://example.invalid")
        monkeypatch.delenv(missing, raising=False)
        config = read_vision_config()
        assert config.usable is False
        assert config.problems != []

    def test_a_key_and_an_ack_with_no_endpoint_is_not_reported_as_enabled(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Claiming ENABLED with nothing to call would be a lie that costs someone an afternoon.
        monkeypatch.setenv(KEY_ENV, FAKE_KEY)
        monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
        with caplog.at_level(logging.DEBUG):
            log_startup_configuration(read_vision_config(), [])
        assert "ENABLED" not in caplog.text
        assert "DISABLED" in caplog.text


class TestGitIgnore:
    """`.env` must be ignored and `.env.example` must not. Asks git, rather than re-implementing it.

    The negation matters: `.env.*` hides `.env.example` too, which leaves the next person with nothing
    to copy from. That was the state until a `!.env.example` line was added, and this test is what
    stops it coming back.
    """

    @staticmethod
    def _ignored(path: str) -> bool | None:
        """True when git would ignore the path. None when git is unavailable.

        Uses `git status --porcelain`, not `git check-ignore`: for a NEGATION pattern check-ignore
        reports the matching line and exits 0 even though the file is not ignored, which reads as the
        opposite of the truth.
        """
        import subprocess

        repo = Path(__file__).resolve().parents[3]
        try:
            result = subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=all", "--", path],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=30,
            )
            tracked = subprocess.run(
                ["git", "ls-files", "--error-unmatch", "--", path],
                cwd=repo,
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        # Visible to git if it is either tracked or reported as untracked.
        return not (result.stdout.strip() or tracked.returncode == 0)

    def test_the_real_env_file_is_ignored(self) -> None:
        ignored = self._ignored("apps/api/.env")
        if ignored is None:
            pytest.skip("git unavailable")
        assert ignored is True, "apps/api/.env would be committed - it holds a live credential"

    def test_the_example_is_not_ignored(self) -> None:
        ignored = self._ignored("apps/api/.env.example")
        if ignored is None:
            pytest.skip("git unavailable")
        assert ignored is False, ".env.example must be committable: it documents the variable names"

    def test_the_example_holds_no_real_key(self) -> None:
        # The whole reason it is committable.
        example = Path(__file__).resolve().parents[1] / ".env.example"
        if not example.is_file():
            pytest.skip(".env.example absent")
        body = example.read_text(encoding="utf-8")
        for line in body.splitlines():
            if line.startswith(f"{KEY_ENV}="):
                value = line.partition("=")[2].strip()
                assert is_placeholder(value), f".env.example carries a non-placeholder key: {redact(value)}"
