"""The smoke runner and scorer, with a fake transport.

**No socket is opened anywhere in this file.** The transport is injected, which is the only reason the
timeout, connection-error and malformed-body cases are testable at all.

The most valuable test here is `test_the_predictions_csv_is_loadable_by_the_real_loader`: the runner's
whole design claim is that it emits the EXISTING predictions schema so the existing scorer works
unchanged. If that ever stops being true, the two halves have drifted and the metrics are no longer
the tested ones.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cv_eval.groundtruth import load_predictions
from cv_eval.metrics import MIN_SAMPLES_FOR_TAIL_CLAIM
from cv_eval.smoke.record import Outcome, RunRecord, read_run_log, write_predictions, write_run_log
from cv_eval.smoke.run import main as run_main
from cv_eval.smoke.run import (
    build_multipart,
    read_manifest,
    run_folder,
    run_one,
    validate_body,
)
from cv_eval.smoke.score import MIN_MEALS_FOR_ACCURACY_CLAIM, build_report, reliability_section

from .synthetic import csv_file, row

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x11" * 64 + b"\xff\xd9"


def wire_estimate(**over: object) -> dict[str, object]:
    """The same fixture shape the API and mobile suites use, so a contract drift fails somewhere."""
    body: dict[str, object] = {
        "kind": "ESTIMATE",
        "items": [
            {
                "label": "khobz (semolina round)",
                "quantity": "2 rounds",
                "carbs": {"low_g": 40.0, "central_g": 52.0, "high_g": 64.0},
                "confidence": 0.7,
                "basis": "user_count",
            }
        ],
        "total": {"low_g": 40.0, "central_g": 52.0, "high_g": 64.0},
        "confidence": 0.7,
        "model_version": "fake-vision-v0",
    }
    body.update(over)
    return body


def responder(status: int, body: object):
    """A transport that answers with a fixed status and body, and counts its calls."""
    calls: list[str] = []

    def transport(url: str, data: bytes, content_type: str, timeout: float):
        calls.append(url)
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return status, raw

    transport.calls = calls  # type: ignore[attr-defined]
    return transport


def raiser(exc: Exception):
    def transport(url: str, data: bytes, content_type: str, timeout: float):
        raise exc

    return transport


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "meal.jpg"
    path.write_bytes(JPEG)
    return path


def one(photo_path: Path, transport) -> RunRecord:
    return run_one(
        meal_id="M1",
        photo_path=photo_path,
        icr=10.0,
        base_url="http://localhost:8000",
        transport=transport,
        timeout=5.0,
    )


# ---------------------------------------------------------------------------------------------
# Every outcome is reachable
# ---------------------------------------------------------------------------------------------


class TestOutcomes:
    def test_a_good_estimate(self, photo: Path) -> None:
        record = one(photo, responder(200, wire_estimate()))
        assert record.outcome is Outcome.ESTIMATE
        assert record.contract_ok is True
        assert record.failure_detail == ""
        assert (record.low_g, record.central_g, record.high_g) == (40.0, 52.0, 64.0)
        assert record.confidence == 0.7
        assert record.model_version == "fake-vision-v0"
        # Item 1 asks for latency on every photo; it is measured even when nothing went wrong.
        assert record.latency_ms >= 0

    def test_a_declined_estimate_is_not_a_failure(self, photo: Path) -> None:
        record = one(
            photo,
            responder(200, {"kind": "LOW_CONFIDENCE", "reason": "TOO_DARK", "model_version": "v0"}),
        )
        assert record.outcome is Outcome.LOW_CONFIDENCE
        assert record.outcome.is_abstention
        assert record.outcome.is_failure is False
        assert record.contract_ok is True
        assert record.central_g is None

    def test_unrecognized(self, photo: Path) -> None:
        record = one(
            photo,
            responder(200, {"kind": "UNRECOGNIZED", "reason": "NO_FOOD_DETECTED", "model_version": "v0"}),
        )
        assert record.outcome is Outcome.UNRECOGNIZED
        assert record.reason == "NO_FOOD_DETECTED"

    def test_a_timeout(self, photo: Path) -> None:
        record = one(photo, raiser(TimeoutError("read timed out")))
        assert record.outcome is Outcome.TIMEOUT
        assert record.outcome.is_failure
        assert "timed out" in record.failure_detail

    def test_a_connection_error(self, photo: Path) -> None:
        record = one(photo, raiser(ConnectionRefusedError("nothing listening")))
        assert record.outcome is Outcome.TRANSPORT_ERROR
        assert "ConnectionRefusedError" in record.failure_detail

    def test_an_http_error_from_our_own_server(self, photo: Path) -> None:
        record = one(photo, responder(503, b'{"detail":"demo acknowledgement missing"}'))
        assert record.outcome is Outcome.HTTP_ERROR
        assert record.http_status == 503
        assert "demo acknowledgement" in record.failure_detail

    def test_a_body_that_is_not_json(self, photo: Path) -> None:
        record = one(photo, responder(200, b"<html>captive portal</html>"))
        assert record.outcome is Outcome.CONTRACT_FAILED
        assert "not JSON" in record.failure_detail

    def test_an_unreadable_photo_sends_nothing(self, tmp_path: Path) -> None:
        transport = responder(200, wire_estimate())
        record = run_one(
            meal_id="M1",
            photo_path=tmp_path / "absent.jpg",
            icr=10.0,
            base_url="http://localhost:8000",
            transport=transport,
            timeout=5.0,
        )
        assert record.outcome is Outcome.PHOTO_UNREADABLE
        assert transport.calls == [], "a file that could not be read must not be sent"

    def test_the_sha_prefix_identifies_the_photo_without_keeping_it(self, photo: Path) -> None:
        record = one(photo, responder(200, wire_estimate()))
        assert len(record.sha256_16) == 16
        assert record.photo_bytes == len(JPEG)
        # The bytes themselves are nowhere in the record.
        assert JPEG not in repr(record).encode()


# ---------------------------------------------------------------------------------------------
# The third reading of the contract
# ---------------------------------------------------------------------------------------------


class TestContractValidation:
    def test_the_valid_fixture_passes(self) -> None:
        # The control: without this every rejection test below could pass for the wrong reason.
        assert validate_body(wire_estimate()) == ("ESTIMATE", "")

    @pytest.mark.parametrize(
        ("name", "body"),
        [
            ("not an object", ["estimate"]),
            ("no kind", {"model_version": "v0"}),
            ("an unknown kind", {"kind": "PROBABLY_FINE", "model_version": "v0"}),
            ("no model_version", {"kind": "UNRECOGNIZED", "reason": "TOO_DARK"}),
            ("a refusal with no reason", {"kind": "UNRECOGNIZED", "model_version": "v0"}),
        ],
    )
    def test_structural_problems_are_named(self, name: str, body: object) -> None:
        _, problem = validate_body(body)
        assert problem != "", name

    @pytest.mark.parametrize(
        ("name", "over"),
        [
            ("no items", {"items": []}),
            ("high below low", {"total": {"low_g": 100.0, "central_g": 90.0, "high_g": 80.0}}),
            ("a negative low", {"total": {"low_g": -1.0, "central_g": 50.0, "high_g": 60.0}}),
            ("above the 400 g ceiling", {"total": {"low_g": 0.0, "central_g": 10.0, "high_g": 900.0}}),
            ("confidence above 1", {"confidence": 1.5}),
            ("confidence as a bool", {"confidence": True}),
        ],
    )
    def test_numeric_problems_are_named(self, name: str, over: dict) -> None:
        kind, problem = validate_body(wire_estimate(**over))
        assert kind == "ESTIMATE", name
        assert problem != "", name

    @pytest.mark.parametrize(
        ("name", "item_over"),
        [
            ("an unknown basis", {"basis": "vibes"}),
            ("an empty label", {"label": ""}),
            ("a missing quantity", {"quantity": ""}),
            ("item confidence out of range", {"confidence": 9}),
            ("item carbs unordered", {"carbs": {"low_g": 10.0, "central_g": 5.0, "high_g": 20.0}}),
        ],
    )
    def test_problems_inside_an_item_are_named_with_their_index(self, name: str, item_over: dict) -> None:
        body = wire_estimate()
        items = [{**body["items"][0], **item_over}]  # type: ignore[index]
        _, problem = validate_body({**body, "items": items})
        assert "items[0]" in problem, name

    def test_a_declared_estimate_that_fails_still_reports_its_declared_kind(self) -> None:
        # "the model said ESTIMATE and then produced something unusable" is a different finding from
        # "the model declined", and the log has to be able to tell them apart.
        kind, problem = validate_body(wire_estimate(items=[]))
        assert kind == "ESTIMATE"
        assert problem != ""


# ---------------------------------------------------------------------------------------------
# The integration point: what the runner writes, the existing loader reads
# ---------------------------------------------------------------------------------------------


class TestPredictionsHandoff:
    def test_the_predictions_csv_is_loadable_by_the_real_loader(self, tmp_path: Path) -> None:
        # THE test for the whole design claim: no new metric code, because the runner writes the
        # schema the existing scorer already reads.
        records = [
            _record("M1", Outcome.ESTIMATE, low=40, central=52, high=64, confidence=0.7),
            _record("M2", Outcome.LOW_CONFIDENCE, reason="TOO_DARK"),
            _record("M3", Outcome.TIMEOUT),
            _record("M4", Outcome.CONTRACT_FAILED),
        ]
        path = tmp_path / "predictions.csv"
        write_predictions(path, records, "vision-endpoint-smoke")

        loaded = load_predictions(path)
        assert len(loaded) == 4
        by_id = {p.meal_id: p for p in loaded}
        assert by_id["M1"].kind == "ESTIMATE"
        assert by_id["M1"].central_g == 52
        # Every non-estimate becomes an abstention with a reason and NO numbers.
        for meal_id in ("M2", "M3", "M4"):
            assert by_id[meal_id].kind in {"LOW_CONFIDENCE", "UNRECOGNIZED"}
            assert by_id[meal_id].central_g is None
            assert by_id[meal_id].reason != ""

    def test_a_failure_never_arrives_downstream_as_a_number(self, tmp_path: Path) -> None:
        # A timeout that carried a number would be scored as if the model had answered.
        path = tmp_path / "p.csv"
        write_predictions(path, [_record("M1", Outcome.TIMEOUT, low=1, central=2, high=3)], "x")
        assert load_predictions(path)[0].central_g is None

    def test_the_run_log_round_trips(self, tmp_path: Path) -> None:
        records = [
            _record("M1", Outcome.ESTIMATE, low=40, central=52, high=64, confidence=0.7),
            _record("M2", Outcome.TIMEOUT),
        ]
        path = tmp_path / "run-log.csv"
        write_run_log(path, records)
        assert read_run_log(path) == records


# ---------------------------------------------------------------------------------------------
# Reliability reporting
# ---------------------------------------------------------------------------------------------


class TestReliability:
    def test_zero_failures_still_bounds_the_rate(self) -> None:
        # The reason these are exact intervals: 0 of 8 is "below 36.9 %", not "0 %". A bootstrap
        # cannot say that, having no event to resample.
        text = "\n".join(reliability_section([_record(f"M{i}", Outcome.ESTIMATE) for i in range(8)]))
        assert "0/8 = 0.0 %" in text
        assert "36.9 %" in text

    def test_total_failure_bounds_the_rate_from_below(self) -> None:
        text = "\n".join(reliability_section([_record(f"M{i}", Outcome.CONTRACT_FAILED) for i in range(8)]))
        assert "8/8 = 100.0 %" in text
        assert "63.1" in text

    def test_abstentions_are_reported_separately_from_failures(self) -> None:
        records = [
            _record("M1", Outcome.ESTIMATE),
            _record("M2", Outcome.LOW_CONFIDENCE, reason="TOO_DARK"),
            _record("M3", Outcome.UNRECOGNIZED, reason="NO_FOOD_DETECTED"),
            _record("M4", Outcome.TIMEOUT),
        ]
        text = "\n".join(reliability_section(records))
        assert "model declined (not a failure) | 2/4" in text
        assert "Any failure at all: 1/4" in text

    def test_latency_p95_is_withheld_below_the_tail_gate(self) -> None:
        text = "\n".join(reliability_section([_record(f"M{i}", Outcome.ESTIMATE) for i in range(10)]))
        assert "not reliable at this n" in text
        # The slowest IS shown: it is the worst wait actually observed, not an estimate.
        assert "| slowest |" in text

    def test_latency_p95_appears_at_the_tail_gate(self) -> None:
        records = [_record(f"M{i}", Outcome.ESTIMATE) for i in range(MIN_SAMPLES_FOR_TAIL_CLAIM)]
        text = "\n".join(reliability_section(records))
        assert "not reliable at this n" not in text

    def test_failure_details_are_counted_and_named(self) -> None:
        records = [
            _record("M1", Outcome.CONTRACT_FAILED, detail="items is missing or empty"),
            _record("M2", Outcome.CONTRACT_FAILED, detail="items is missing or empty"),
            _record("M3", Outcome.CONTRACT_FAILED, detail="total.high_g exceeds the 400 g ceiling"),
        ]
        text = "\n".join(reliability_section(records))
        assert "| 2 | items is missing or empty |" in text
        assert "400 g ceiling" in text

    def test_no_photographs_does_not_divide_by_zero(self) -> None:
        text = "\n".join(reliability_section([]))
        assert "no photographs" in text


# ---------------------------------------------------------------------------------------------
# The verdict gate
# ---------------------------------------------------------------------------------------------


class TestVerdict:
    def _run_dir(self, tmp_path: Path, meal_ids: list[str]) -> Path:
        run_dir = tmp_path / "run"
        records = [_record(m, Outcome.ESTIMATE, low=45, central=50, high=55, confidence=0.7) for m in meal_ids]
        write_run_log(run_dir / "run-log.csv", records)
        write_predictions(run_dir / "predictions.csv", records, "vision-endpoint-smoke")
        return run_dir

    def _ground_truth(self, tmp_path: Path, meal_ids: list[str]) -> Path:
        rows = [
            row(
                meal_id=meal_id,
                dish_id="khobz",
                photo_filename=f"{meal_id}.jpg",
                grams_as_served="100",
                carbs_per_100g="50",
                plate_total_g="100",
            )
            for meal_id in meal_ids
        ]
        return csv_file(rows, tmp_path, name="gt.csv")

    def test_below_the_gate_the_numbers_are_diagnostics(self, tmp_path: Path) -> None:
        ids = [f"M{i}" for i in range(MIN_MEALS_FOR_ACCURACY_CLAIM - 1)]
        report, code = build_report(self._ground_truth(tmp_path, ids), self._run_dir(tmp_path, ids), None)
        assert code == 0
        assert "INSUFFICIENT DATA" in report
        assert "DIAGNOSTICS, not findings" in report
        # Still printed: a blank page cannot show that the pipeline produces sane numbers.
        assert "## Carbohydrate error" in report

    def test_at_the_gate_the_suppression_lifts(self, tmp_path: Path) -> None:
        ids = [f"M{i}" for i in range(MIN_MEALS_FOR_ACCURACY_CLAIM)]
        report, code = build_report(self._ground_truth(tmp_path, ids), self._run_dir(tmp_path, ids), None)
        assert code == 0
        assert "INSUFFICIENT DATA" not in report
        assert "clears the minimum" in report
        # ...but the threshold is still called a placeholder, because it is one.
        assert "PLACEHOLDER" in report

    def test_the_report_carries_every_existing_metric_section(self, tmp_path: Path) -> None:
        ids = [f"M{i}" for i in range(5)]
        report, _ = build_report(self._ground_truth(tmp_path, ids), self._run_dir(tmp_path, ids), None)
        for heading in (
            "## Carbohydrate error",
            "## Interval quality",
            "## Dose error, after pen rounding",
            "## Per-dish coverage register",
            "## Acceptance thresholds",
        ):
            assert heading in report, heading
        # And the reliability half, which is the part a smoke run can answer.
        assert "## Did the flow work?" in report

    def test_the_report_never_claims_a_pass(self, tmp_path: Path) -> None:
        ids = [f"M{i}" for i in range(5)]
        report, _ = build_report(self._ground_truth(tmp_path, ids), self._run_dir(tmp_path, ids), None)
        lowered = report.lower()
        # The word "acceptable" DOES appear, in the acceptance-threshold table's row labels
        # ("Max acceptable carb MAE"), which is the table that is deliberately left empty. What must
        # never appear is a verdict about this run.
        for claim in (
            "within acceptable",
            "meets the threshold",
            "accuracy is good",
            "ready for",
            "validated",
        ):
            assert claim not in lowered, claim
        # "is acceptable" DOES appear - inside the disclaimer, which is the opposite of a claim.
        assert "does not decide whether anything is acceptable" in report
        # And the thresholds are still unset, so nothing could have been compared against them.
        assert "_not set_" in report

    def test_ground_truth_errors_block_scoring(self, tmp_path: Path) -> None:
        run_dir = self._run_dir(tmp_path, ["M0"])
        bad = csv_file(
            [row(meal_id="M0", grams_as_served="-5", photo_filename="M0.jpg")], tmp_path, name="bad.csv"
        )
        report, code = build_report(bad, run_dir, None)
        assert code == 1
        assert "Refusing to score" in report
        # Nothing was scored, so no metric section may appear.
        assert "## Carbohydrate error" not in report

    def test_ground_truth_warnings_do_not_block(self, tmp_path: Path) -> None:
        run_dir = self._run_dir(tmp_path, ["M0"])
        warn = csv_file(
            [
                row(
                    meal_id="M0",
                    photo_filename="M0.jpg",
                    composition_source="SYNTHETIC-table",
                    plate_total_g="",
                )
            ],
            tmp_path,
            name="warn.csv",
        )
        report, code = build_report(warn, run_dir, None)
        assert code == 0
        assert "do not block scoring" in report


# ---------------------------------------------------------------------------------------------
# The CLI rails
# ---------------------------------------------------------------------------------------------


class TestCliRails:
    def _manifest(self, tmp_path: Path, rows: list[tuple[str, str]]) -> Path:
        path = tmp_path / "manifest.csv"
        body = "meal_id,photo_filename\n" + "".join(f"{m},{f}\n" for m, f in rows)
        path.write_text(body, encoding="utf-8")
        return path

    def test_it_refuses_without_the_key_confirmation(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / "a.jpg").write_bytes(JPEG)
        manifest = self._manifest(tmp_path, [("M1", "a.jpg")])
        code = run_main(
            ["--photos", str(tmp_path), "--manifest", str(manifest), "--out-dir", str(tmp_path / "out"),
             "--icr", "10"]
        )
        assert code == 2
        assert "Refusing to run" in capsys.readouterr().err
        assert not (tmp_path / "out").exists()

    def test_dry_run_opens_no_socket_and_needs_no_confirmation(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (tmp_path / "a.jpg").write_bytes(JPEG)
        manifest = self._manifest(tmp_path, [("M1", "a.jpg")])
        code = run_main(
            ["--photos", str(tmp_path), "--manifest", str(manifest), "--out-dir", str(tmp_path / "out"),
             "--icr", "10", "--dry-run"]
        )
        out = capsys.readouterr().out
        assert code == 0
        assert "DRY RUN" in out
        assert "no request will be made" in out
        assert "a.jpg" in out

    def test_dry_run_reports_a_missing_photo_as_a_failure(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        manifest = self._manifest(tmp_path, [("M1", "absent.jpg")])
        code = run_main(
            ["--photos", str(tmp_path), "--manifest", str(manifest), "--out-dir", str(tmp_path / "o"),
             "--icr", "10", "--dry-run"]
        )
        assert code == 1
        assert "MISSING" in capsys.readouterr().out

    def test_a_bad_manifest_is_refused_before_anything_else(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bad = tmp_path / "m.csv"
        bad.write_text("wrong,columns\n1,2\n", encoding="utf-8")
        code = run_main(
            ["--photos", str(tmp_path), "--manifest", str(bad), "--out-dir", str(tmp_path / "o"),
             "--icr", "10", "--dry-run"]
        )
        assert code == 2
        assert "manifest unusable" in capsys.readouterr().err

    def test_a_repeated_meal_id_is_refused(self, tmp_path: Path) -> None:
        manifest = self._manifest(tmp_path, [("M1", "a.jpg"), ("M1", "b.jpg")])
        with pytest.raises(ValueError, match="repeated meal_ids"):
            read_manifest(manifest)

    def test_the_delay_between_requests_is_honoured(self, tmp_path: Path) -> None:
        for name in ("a.jpg", "b.jpg", "c.jpg"):
            (tmp_path / name).write_bytes(JPEG)
        slept: list[float] = []
        run_folder(
            photos_dir=tmp_path,
            manifest=[("M1", "a.jpg"), ("M2", "b.jpg"), ("M3", "c.jpg")],
            icr=10.0,
            base_url="http://localhost:8000",
            transport=responder(200, wire_estimate()),
            delay=1.5,
            sleep=slept.append,
        )
        # Between requests, not before the first: three photos, two waits.
        assert slept == [1.5, 1.5]

    def test_multipart_carries_both_parts_and_the_photo_bytes(self) -> None:
        body, content_type = build_multipart(JPEG, "meal.jpg", 12.5)
        assert content_type.startswith("multipart/form-data; boundary=")
        assert b'name="photo"; filename="meal.jpg"' in body
        assert b'name="icr"' in body
        assert b"12.5" in body
        assert JPEG in body

    def test_the_boundary_cannot_collide_with_the_photo(self) -> None:
        body, content_type = build_multipart(JPEG, "m.jpg", 10.0)
        boundary = content_type.split("boundary=")[1]
        assert JPEG.count(boundary.encode()) == 0
        # Two calls must not reuse a boundary either.
        _, other = build_multipart(JPEG, "m.jpg", 10.0)
        assert other != content_type


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------


def _record(
    meal_id: str,
    outcome: Outcome,
    *,
    low: float | None = None,
    central: float | None = None,
    high: float | None = None,
    confidence: float | None = None,
    reason: str = "",
    detail: str = "",
    latency_ms: float = 120.0,
) -> RunRecord:
    return RunRecord(
        meal_id=meal_id,
        photo_filename=f"{meal_id}.jpg",
        outcome=outcome,
        latency_ms=latency_ms,
        http_status=200 if outcome.is_estimate or outcome.is_abstention else None,
        contract_ok=outcome.is_estimate or outcome.is_abstention,
        failure_detail=detail,
        kind=outcome.value if outcome.is_estimate or outcome.is_abstention else "",
        reason=reason,
        low_g=low,
        central_g=central,
        high_g=high,
        confidence=confidence,
        model_version="fake-vision-v0",
        photo_bytes=len(JPEG),
        sha256_16="0123456789abcdef",
    )


class TestNothingLandsInGit:
    """Asks git itself whether a photo or a run output would be committed.

    Deliberately not a re-implementation of gitignore matching: the only answer that matters is the
    one `git check-ignore` gives, because that is what will actually decide at commit time.
    """

    @staticmethod
    def _check_ignore(path: str) -> bool | None:
        """True/False, or None when git is unavailable and the test should skip."""
        import subprocess

        repo = Path(__file__).resolve().parents[3]
        try:
            result = subprocess.run(
                ["git", "check-ignore", "-q", path],
                cwd=repo,
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        # 0 = ignored, 1 = not ignored, anything else = git could not answer.
        return True if result.returncode == 0 else (False if result.returncode == 1 else None)

    @pytest.mark.parametrize(
        "path",
        [
            "tools/cv-eval/photos/MEAL-001.jpg",
            "tools/cv-eval/photos/MEAL-001.jpeg",
            "tools/cv-eval/photos/MEAL-001.HEIC",
            "tools/cv-eval/runs/2026-10-06/run-log.csv",
            "tools/cv-eval/runs/2026-10-06/predictions.csv",
            "apps/mobile/smoke-runs/anything.csv",
            "some/deep/path/meal.png",
        ],
    )
    def test_photos_and_run_outputs_are_ignored(self, path: str) -> None:
        ignored = self._check_ignore(path)
        if ignored is None:
            pytest.skip("git unavailable; cannot ask the only authority that matters")
        assert ignored is True, f"{path} would be committed"

    def test_the_check_can_fail_so_the_tests_above_mean_something(self) -> None:
        # A check-ignore that answered "ignored" for everything would make the suite vacuous.
        ignored = self._check_ignore("tools/cv-eval/cv_eval/smoke/run.py")
        if ignored is None:
            pytest.skip("git unavailable")
        assert ignored is False
