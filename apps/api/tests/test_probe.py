"""The single-photo probe. No socket is opened in this file.

Two things matter enough to be tested rather than reasoned about:

1. **it refuses to be a batch** - a directory, a second `--photo`, anything but one file;
2. **it refuses to call anything without `--i-have-the-key-set`**, and `--dry-run` opens no socket.

Both are the executable form of "do not run a batch until I have read the single-photo result". A
rule enforced by my remembering it is not enforced.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from insuliscan_api.config import (
    DEMO_ACK_ENV,
    DEMO_ACK_VALUE,
    ENDPOINT_ENV,
    KEY_ENV,
    LEGACY_KEY_ENV,
    MODEL_ENV,
)
from insuliscan_api import config as config_module
from insuliscan_api.vision import probe as probe_module
from insuliscan_api.vision.contract import CvReason, unrecognized
from insuliscan_api.vision.probe import build_parser, describe_result, main, read_photo

FAKE_KEY = "nvapi-TESTKEY-must-never-be-logged-0123456789abcdef"

#: A structurally valid JPEG with an APP1 (EXIF) segment to strip, so the probe's strip step is real.
JPEG_WITH_EXIF = (
    b"\xff\xd8"
    + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    # APP1 length 0x0018 = 2 (the length field) + 6 ("Exif\0\0") + 16, so the walker can parse it.
    + b"\xff\xe1\x00\x18Exif\x00\x00" + b"GPS-HERE" * 2
    + b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00" + b"\x5a" * 200
    + b"\xff\xd9"
)


@pytest.fixture(autouse=True)
def configured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A complete FAKE configuration, and a `.env` that does not exist, so no real key is ever read."""
    monkeypatch.delenv(LEGACY_KEY_ENV, raising=False)
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    monkeypatch.setenv(ENDPOINT_ENV, "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv(MODEL_ENV, "meta/llama-3.2-11b-vision-instruct")
    monkeypatch.setenv(DEMO_ACK_ENV, DEMO_ACK_VALUE)
    # Point .env loading at a file that does not exist: these tests must never read the real key,
    # and `configure()` resolves ENV_FILE from the config module at call time.
    monkeypatch.setattr(config_module, "ENV_FILE", tmp_path / "absent.env")


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "my-lunch.jpg"
    path.write_bytes(JPEG_WITH_EXIF)
    return path


@pytest.fixture
def no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any real call fail loudly. A probe test that quietly dialled out would be the worst bug
    this file could have, so it is made impossible rather than avoided."""

    class Forbidden:
        async def estimate_with_raw(self, jpeg: bytes):  # noqa: ANN202
            raise AssertionError("the probe opened a socket in a test")

    monkeypatch.setattr(probe_module, "HttpVisionClient", Forbidden)


# ---------------------------------------------------------------------------------------------
# It is one photograph
# ---------------------------------------------------------------------------------------------


class TestItRefusesToBeABatch:
    def test_a_directory_is_refused_by_name(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit) as exit_info:
            read_photo(tmp_path)
        assert "not a batch" in str(exit_info.value)

    def test_a_second_photo_argument_still_yields_exactly_one_photo(self, tmp_path: Path) -> None:
        # argparse is last-one-wins rather than an error here, which is fine: `photo` is a single
        # Path, not a list, so no spelling of the arguments can turn this into a batch. Asserted
        # rather than assumed, because "it takes one file" is the whole safety property.
        args = build_parser().parse_args(
            ["--photo", str(tmp_path / "a.jpg"), "--photo", str(tmp_path / "b.jpg")]
        )
        assert args.photo == tmp_path / "b.jpg"
        assert isinstance(args.photo, Path)

    def test_one_photo_parses(self, photo: Path) -> None:
        args = build_parser().parse_args(["--photo", str(photo)])
        assert args.photo == photo
        assert args.i_have_the_key_set is False
        assert args.dry_run is False

    def test_there_is_no_folder_or_glob_option(self) -> None:
        options = {action.dest for action in build_parser()._actions}
        assert {"folder", "dir", "glob", "photos"} & options == set()


class TestReadPhoto:
    def test_a_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit) as exit_info:
            read_photo(tmp_path / "nope.jpg")
        assert "no such file" in str(exit_info.value)

    def test_a_non_jpeg_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "notes.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        with pytest.raises(SystemExit) as exit_info:
            read_photo(path)
        assert "JPEG only" in str(exit_info.value)

    def test_a_malformed_jpeg_is_refused_rather_than_sent(self, tmp_path: Path) -> None:
        # The server does the same: if the structure cannot be walked, the metadata cannot be shown
        # to be gone, and sending it anyway would defeat the strip.
        path = tmp_path / "truncated.jpg"
        path.write_bytes(b"\xff\xd8\xff\xe1\xff\xff")
        with pytest.raises(SystemExit) as exit_info:
            read_photo(path)
        assert "cannot be shown removed" in str(exit_info.value)

    def test_metadata_actually_comes_off(self, photo: Path) -> None:
        stripped = read_photo(photo)
        assert b"GPS-HERE" not in stripped
        assert len(stripped) < len(JPEG_WITH_EXIF)


# ---------------------------------------------------------------------------------------------
# Nothing goes out without the flag
# ---------------------------------------------------------------------------------------------


class TestItRefusesToCall:
    def test_without_the_flag_nothing_is_sent(
        self, photo: Path, no_socket: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--photo", str(photo)]) == 2
        out = capsys.readouterr().out
        assert "--i-have-the-key-set" in out
        assert "data-protection.md items 16-18" in out

    def test_dry_run_opens_no_socket_and_prints_the_request(
        self, photo: Path, no_socket: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--photo", str(photo), "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "no socket is opened" in out
        assert '"image_url"' in out
        # The base64 is truncated, and the key is nowhere.
        assert "base64 chars truncated" in out
        assert FAKE_KEY not in out

    def test_a_missing_endpoint_stops_it_before_any_call(
        self, photo: Path, no_socket: None, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.delenv(ENDPOINT_ENV, raising=False)
        assert main(["--photo", str(photo), "--i-have-the-key-set"]) == 2
        out = capsys.readouterr().out
        assert ENDPOINT_ENV in out
        assert "Nothing was sent" in out

    def test_a_placeholder_key_stops_it_before_any_call(
        self, photo: Path, no_socket: None, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv(KEY_ENV, "your-key-here")
        assert main(["--photo", str(photo), "--i-have-the-key-set"]) == 2
        assert "placeholder" in capsys.readouterr().out

    def test_an_oversized_photo_is_refused_locally(
        self, tmp_path: Path, no_socket: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        big = tmp_path / "big.jpg"
        big.write_bytes(
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            + b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00"
            + b"\x5a" * 200_000
            + b"\xff\xd9"
        )
        assert main(["--photo", str(big), "--i-have-the-key-set"]) == 1
        assert "REFUSED LOCALLY" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------
# What it reports, with a fake client in place of the network
# ---------------------------------------------------------------------------------------------


def fake_client(monkeypatch: pytest.MonkeyPatch, result: object, raw: str) -> None:
    class Fake:
        async def estimate_with_raw(self, jpeg: bytes):  # noqa: ANN202
            return result, raw

    monkeypatch.setattr(probe_module, "HttpVisionClient", Fake)


ESTIMATE_BODY = {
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


def as_estimate() -> object:
    from pydantic import TypeAdapter

    from insuliscan_api.vision.contract import CvResult

    return TypeAdapter(CvResult).validate_python(ESTIMATE_BODY)


class TestReporting:
    def test_an_estimate_prints_the_range_the_latency_and_the_raw_body(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        raw = json.dumps({"choices": [{"message": {"content": json.dumps(ESTIMATE_BODY)}}]})
        fake_client(monkeypatch, as_estimate(), raw)

        code = main(
            ["--photo", str(photo), "--i-have-the-key-set", "--out-dir", str(tmp_path / "out")]
        )
        out = capsys.readouterr().out

        assert code == 0
        assert "PASSED contract validation" in out
        assert "52.0 g" in out
        assert "range 40.0-64.0 g" in out
        assert "latency" in out
        assert "RAW MODEL RESPONSE" in out
        assert "mapped CvResult" in out
        # The prototype banner, top and bottom.
        assert out.count("PROTOTYPE - not for real dosing") >= 2
        assert FAKE_KEY not in out

    def test_the_raw_body_is_written_to_the_out_dir(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        raw = json.dumps({"choices": [{"message": {"content": json.dumps(ESTIMATE_BODY)}}]})
        fake_client(monkeypatch, as_estimate(), raw)
        out_dir = tmp_path / "out"

        main(["--photo", str(photo), "--i-have-the-key-set", "--out-dir", str(out_dir)])
        capsys.readouterr()

        written = list(out_dir.glob("raw-*.json"))
        assert len(written) == 1
        assert written[0].read_text(encoding="utf-8") == raw

    def test_a_long_body_is_truncated_on_screen_but_not_on_disk(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        raw = json.dumps({"choices": [{"message": {"content": "x" * 9000}}]})
        fake_client(monkeypatch, unrecognized(CvReason.MODEL_OUTPUT_INVALID), raw)
        out_dir = tmp_path / "out"

        main(
            [
                "--photo", str(photo), "--i-have-the-key-set",
                "--out-dir", str(out_dir), "--raw-chars", "200",
            ]
        )
        out = capsys.readouterr().out

        assert "more chars; the full body is in the file" in out
        assert len(list(out_dir.glob("raw-*.json"))[0].read_text(encoding="utf-8")) == len(raw)

    def test_an_invalid_reply_exits_non_zero_and_says_the_flow_is_at_stake(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_client(monkeypatch, unrecognized(CvReason.MODEL_OUTPUT_INVALID), "not our shape")
        code = main(
            ["--photo", str(photo), "--i-have-the-key-set", "--out-dir", str(tmp_path / "out")]
        )
        out = capsys.readouterr().out
        assert code == 1
        assert "FAILED contract validation" in out
        assert "viable" in out

    def test_an_unavailable_model_exits_non_zero_and_names_the_likely_causes(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_client(monkeypatch, unrecognized(CvReason.MODEL_UNAVAILABLE), "")
        code = main(
            ["--photo", str(photo), "--i-have-the-key-set", "--out-dir", str(tmp_path / "out")]
        )
        out = capsys.readouterr().out
        assert code == 1
        assert "NO ANSWER" in out
        assert "wrong model id" in out
        assert "the call did not complete" in out

    def test_an_honest_refusal_is_not_a_failure(
        self, photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # The model declining is the design working. Exit 0, and the text must say so, or the first
        # real run gets read as a broken integration.
        fake_client(monkeypatch, unrecognized(CvReason.TOO_DARK), '{"kind":"UNRECOGNIZED"}')
        code = main(
            ["--photo", str(photo), "--i-have-the-key-set", "--out-dir", str(tmp_path / "out")]
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "DECLINED, honestly" in out
        assert "not a failure" in out

    def test_the_key_is_only_ever_described(
        self, photo: Path, no_socket: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main(["--photo", str(photo), "--dry-run"])
        out = capsys.readouterr().out
        assert FAKE_KEY not in out
        assert f"ends ...{FAKE_KEY[-4:]}" in out

    def test_describe_result_covers_every_reason(self) -> None:
        # Every closed-enum reason must produce a sentence; a bare enum name in this output would be
        # the probe failing at its one job.
        for reason in CvReason:
            text = describe_result(unrecognized(reason))
            assert text.strip() != ""
            assert text.endswith((".", '"', "'", ")")), reason
