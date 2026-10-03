"""The ground-truth validator, on SYNTHETIC CSVs only.

No photograph is read anywhere here. The photo tests create empty placeholder files with image
extensions, because the only thing under test is whether a filename is present in a folder - the
validator never opens an image and must not start.

Tests assert on `Problem.code`, not on message prose, so rewording a message is not a test failure.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cv_eval.groundtruth import GroundTruthError, load_dish_ids, load_ground_truth
from cv_eval.validate_ground_truth import (
    CARBS_PER_100G_SUSPICIOUS,
    PLATE_MAX_PLAUSIBLE_G,
    PLATE_TOTAL_TOLERANCE_FRACTION,
    PLATE_TOTAL_TOLERANCE_G,
    StructuralError,
    main,
    validate_ground_truth,
)

from .synthetic import csv_file, row

DATA = Path(__file__).resolve().parent.parent / "data"
DISHES = {"khobz", "harira", "rfissa", "couscous_plain"}


def codes(path: Path, **kwargs: object) -> list[str]:
    report = validate_ground_truth(path, known_dish_ids=DISHES, **kwargs)  # type: ignore[arg-type]
    return [p.code for p in report.problems]


def check(rows: list[dict[str, str]], **kwargs: object) -> list[str]:
    return codes(csv_file(rows), **kwargs)


# --------------------------------------------------------------------------------------
# The headline difference from the loader
# --------------------------------------------------------------------------------------


class TestReportsEverything:
    def test_a_file_with_several_faults_reports_all_of_them(self) -> None:
        # This is the whole reason the validator exists. `load_ground_truth` raises on the first of
        # these and the collector never learns about the other three.
        report = validate_ground_truth(
            csv_file(
                [
                    row(meal_id="M1", grams_as_served="-5", plate_total_g=""),
                    row(meal_id="M2", dish_id="not_a_dish", photo_filename="M2.jpg", plate_total_g=""),
                    row(meal_id="M3", composition_source="", photo_filename="M3.jpg", plate_total_g=""),
                    row(meal_id="M4", carbs_per_100g="140", photo_filename="M4.jpg", plate_total_g=""),
                ]
            ),
            known_dish_ids=DISHES,
        )
        assert [p.code for p in report.errors] == [
            "GRAMS_NOT_POSITIVE",
            "DISH_NOT_IN_LIST",
            "COMPOSITION_SOURCE_BLANK",
            "CARBS_OUT_OF_RANGE",
        ]
        assert not report.ok

    def test_the_loader_still_raises_only_the_first_one(self) -> None:
        # Same file, other front end. Both behaviours are intended; neither is a bug.
        path = csv_file(
            [
                row(meal_id="M1", grams_as_served="-5", plate_total_g=""),
                row(meal_id="M2", carbs_per_100g="140", photo_filename="M2.jpg", plate_total_g=""),
            ]
        )
        with pytest.raises(GroundTruthError, match="grams_as_served must be > 0"):
            load_ground_truth(path, known_dish_ids=DISHES)

    def test_line_numbers_count_the_header_as_line_one(self) -> None:
        report = validate_ground_truth(
            csv_file(
                [
                    row(meal_id="M1", plate_total_g=""),
                    row(meal_id="M2", photo_filename="M2.jpg", plate_total_g=""),
                    row(meal_id="M3", photo_filename="M3.jpg", grams_as_served="0", plate_total_g=""),
                ]
            ),
            known_dish_ids=DISHES,
        )
        (problem,) = report.errors
        assert problem.lines == (4,)  # third data row, header is line 1
        assert "line 4" in problem.message

    def test_a_clean_file_reports_nothing_at_all(self) -> None:
        assert check([row(meal_id="M1")]) == []

    def test_a_clean_report_says_it_cannot_vouch_for_the_weights(self) -> None:
        report = validate_ground_truth(csv_file([row(meal_id="M1")]), known_dish_ids=DISHES)
        rendered = report.render()
        assert "No problems found" in rendered
        assert "does NOT" in rendered and "weights are correct" in rendered


# --------------------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------------------


class TestErrors:
    @pytest.mark.parametrize(
        ("override", "code"),
        [
            ({"meal_id": ""}, "MEAL_ID_BLANK"),
            ({"dish_id": ""}, "DISH_ID_BLANK"),
            ({"dish_id": "tartiflette"}, "DISH_NOT_IN_LIST"),
            ({"component_name": ""}, "COMPONENT_NAME_BLANK"),
            ({"grams_as_served": "0"}, "GRAMS_NOT_POSITIVE"),
            ({"grams_as_served": "-1"}, "GRAMS_NOT_POSITIVE"),
            ({"grams_as_served": "heavy"}, "GRAMS_AS_SERVED_NOT_A_NUMBER"),
            ({"grams_as_served": ""}, "GRAMS_AS_SERVED_NOT_A_NUMBER"),
            ({"carbs_per_100g": "101"}, "CARBS_OUT_OF_RANGE"),
            ({"carbs_per_100g": "-0.5"}, "CARBS_OUT_OF_RANGE"),
            ({"carbs_per_100g": "lots"}, "CARBS_PER_100G_NOT_A_NUMBER"),
            ({"composition_source": ""}, "COMPOSITION_SOURCE_BLANK"),
            ({"composition_version": ""}, "COMPOSITION_VERSION_BLANK"),
            ({"photo_filename": ""}, "PHOTO_FILENAME_BLANK"),
            ({"plate_state": "mid_bite"}, "PLATE_STATE_INVALID"),
            ({"photo_quality": "artistic"}, "PHOTO_QUALITY_INVALID"),
            ({"portion_fraction": "1.5"}, "PORTION_FRACTION_OUT_OF_RANGE"),
            ({"portion_fraction": "0"}, "PORTION_FRACTION_OUT_OF_RANGE"),
            ({"plate_total_g": "0"}, "PLATE_TOTAL_NOT_POSITIVE"),
            ({"plate_total_g": "-100"}, "PLATE_TOTAL_NOT_POSITIVE"),
            ({"plate_total_g": "heavy"}, "PLATE_TOTAL_G_NOT_A_NUMBER"),
        ],
    )
    def test_one_broken_field_produces_its_own_code(
        self, override: dict[str, str], code: str
    ) -> None:
        assert code in check([row(**{"meal_id": "M1", **override})])

    def test_a_blank_portion_fraction_defaults_to_a_whole_portion(self) -> None:
        # Unlike a blank weight, a blank fraction has an unambiguous meaning: all of it.
        assert check([row(meal_id="M1", portion_fraction="")]) == []

    def test_pure_sugar_at_exactly_100_is_allowed(self) -> None:
        # The boundary is inclusive: 100 g of carbs per 100 g is sugar, not a typo.
        problems = check([row(meal_id="M1", carbs_per_100g="100")])
        assert "CARBS_OUT_OF_RANGE" not in problems
        assert problems == ["CARBS_IMPLAUSIBLY_HIGH"]

    def test_a_meal_whose_rows_disagree_on_the_dish_is_refused(self) -> None:
        assert "MEAL_DISH_CONFLICT" in check(
            [
                row(meal_id="M1", dish_id="khobz", plate_total_g="200"),
                row(meal_id="M1", dish_id="harira", plate_total_g="200"),
            ]
        )

    def test_a_meal_stating_two_different_plate_totals_is_refused(self) -> None:
        problems = check(
            [
                row(meal_id="M1", plate_total_g="200"),
                row(meal_id="M1", plate_total_g="250"),
            ]
        )
        assert "PLATE_TOTAL_CONFLICT" in problems
        # And the cross-check is abandoned rather than run against an arbitrary one of the two.
        assert "PLATE_TOTAL_MISMATCH" not in problems

    def test_a_structurally_broken_file_is_refused_before_any_row_is_checked(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "bad.csv"
        path.write_text("meal_id,dish_id\nM1,khobz\n", encoding="utf-8")
        with pytest.raises(StructuralError, match="missing columns"):
            validate_ground_truth(path, known_dish_ids=DISHES)

    def test_an_empty_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(StructuralError, match="no data rows"):
            validate_ground_truth(csv_file([], tmp_path), known_dish_ids=DISHES)

    def test_without_a_dish_list_the_dish_id_is_not_checked_and_the_report_says_so(self) -> None:
        path = csv_file([row(meal_id="M1", dish_id="tartiflette")])
        report = validate_ground_truth(path)
        assert "DISH_NOT_IN_LIST" not in [p.code for p in report.problems]
        assert "NOT checked" in report.render()


# --------------------------------------------------------------------------------------
# Plate total versus the sum of components
# --------------------------------------------------------------------------------------


class TestPlateTotal:
    def _mismatch(
        self, components: list[str], total: str, carbs_per_100g: str = "5", **kwargs: object
    ) -> list[str]:
        # A low carb density keeps these fixtures about weights only - at the default 50 g/100 g a
        # 1 kg dish would also trip MEAL_CARBS_IMPLAUSIBLE and muddy what is being asserted.
        rows = [
            row(
                meal_id="M1",
                component_name=f"component {i}",
                grams_as_served=grams,
                carbs_per_100g=carbs_per_100g,
                plate_total_g=total,
            )
            for i, grams in enumerate(components)
        ]
        return check(rows, **kwargs)

    def test_a_total_matching_the_components_exactly_is_silent(self) -> None:
        assert self._mismatch(["100", "50", "30"], "180") == []

    def test_a_total_inside_the_flat_tolerance_is_silent(self) -> None:
        assert self._mismatch(["100", "50"], "153") == []

    def test_a_total_exactly_at_the_tolerance_is_silent(self) -> None:
        # Inclusive: a difference equal to the allowance is allowed. 150 g of components gives a
        # proportional allowance of 3 g, so the flat 5 g wins.
        assert PLATE_TOTAL_TOLERANCE_G == 5.0
        assert self._mismatch(["100", "50"], "155") == []

    def test_a_total_one_step_past_the_tolerance_is_an_error(self) -> None:
        assert self._mismatch(["100", "50"], "155.01") == ["PLATE_TOTAL_MISMATCH"]

    def test_the_proportional_term_takes_over_on_a_large_dish(self) -> None:
        # 1000 g of components allows 2% = 20 g, well past the flat 5 g.
        assert PLATE_TOTAL_TOLERANCE_FRACTION == 0.02
        assert self._mismatch(["500", "500"], "1018") == []
        assert "PLATE_TOTAL_MISMATCH" in self._mismatch(["500", "500"], "1021")

    def test_a_missing_component_shows_up_as_a_mismatch(self) -> None:
        # The failure this check is for: the plate weighed 400 g and only 285 g of it was written down.
        problems = self._mismatch(["180", "90", "15"], "400")
        assert problems == ["PLATE_TOTAL_MISMATCH"]

    def test_the_mismatch_message_names_both_ways_out(self) -> None:
        report = validate_ground_truth(
            csv_file([row(meal_id="M1", grams_as_served="100", plate_total_g="400")]),
            known_dish_ids=DISHES,
        )
        (problem,) = report.errors
        assert "a weight is wrong" in problem.message
        assert "leave plate_total_g blank" in problem.message

    def test_no_total_is_a_warning_not_an_error(self) -> None:
        # Opt-in by design: the recorded components are the carb-bearing ones, so a plate holding
        # unweighed broth or meat legitimately outweighs their sum. Blank is the honest answer there.
        report = validate_ground_truth(
            csv_file([row(meal_id="M1", plate_total_g="")]), known_dish_ids=DISHES
        )
        assert [p.code for p in report.warnings] == ["PLATE_TOTAL_NOT_RECORDED"]
        assert report.ok

    def test_a_non_positive_total_is_not_also_reported_as_unrecorded(self) -> None:
        # One mistake, one complaint.
        problems = check([row(meal_id="M1", plate_total_g="0")])
        assert problems == ["PLATE_TOTAL_NOT_POSITIVE"]

    def test_the_tolerance_is_configurable_and_the_report_states_the_one_used(self) -> None:
        rows = [row(meal_id="M1", grams_as_served="100", plate_total_g="140")]
        assert check(rows) == ["PLATE_TOTAL_MISMATCH"]
        assert check(rows, tolerance_g=50.0) == []
        report = validate_ground_truth(
            csv_file(rows), known_dish_ids=DISHES, tolerance_g=50.0
        )
        assert "50 g" in report.render()
        assert "PLACEHOLDER" in report.render()


# --------------------------------------------------------------------------------------
# Photos. Filenames only - nothing is opened.
# --------------------------------------------------------------------------------------


class TestPhotos:
    def _folder(self, tmp_path: Path, *names: str) -> Path:
        folder = tmp_path / "photos"
        folder.mkdir()
        for name in names:
            (folder / name).write_bytes(b"")  # a placeholder, not an image
        return folder

    def test_all_component_rows_of_one_meal_share_one_filename_silently(self, tmp_path: Path) -> None:
        # The legitimate case, and the one a naive uniqueness check would wrongly flag.
        folder = self._folder(tmp_path, "M1.jpg")
        assert (
            check(
                [
                    row(meal_id="M1", component_name="potato", grams_as_served="180", plate_total_g="285"),
                    row(meal_id="M1", component_name="carrot", grams_as_served="90", plate_total_g="285"),
                    row(meal_id="M1", component_name="oil", grams_as_served="15", plate_total_g="285"),
                ],
                photos_dir=folder,
            )
            == []
        )

    def test_one_filename_claimed_by_two_meals_is_an_error(self, tmp_path: Path) -> None:
        folder = self._folder(tmp_path, "shared.jpg")
        problems = check(
            [
                row(meal_id="M1", photo_filename="shared.jpg"),
                row(meal_id="M2", photo_filename="shared.jpg"),
            ],
            photos_dir=folder,
        )
        assert problems == ["PHOTO_SHARED_BY_MEALS"]

    def test_a_duplicate_filename_is_caught_without_a_photo_folder(self) -> None:
        # The duplicate rule is about the CSV, so it does not need the photos to be present.
        assert check(
            [
                row(meal_id="M1", photo_filename="shared.jpg"),
                row(meal_id="M2", photo_filename="shared.jpg"),
            ]
        ) == ["PHOTO_SHARED_BY_MEALS"]

    def test_a_missing_file_is_an_error(self, tmp_path: Path) -> None:
        folder = self._folder(tmp_path, "something-else.jpg")
        assert check([row(meal_id="M1", photo_filename="M1.jpg")], photos_dir=folder) == [
            "PHOTO_MISSING"
        ]

    def test_a_case_only_difference_gets_its_own_error(self, tmp_path: Path) -> None:
        # Would pass on Windows and fail in CI on Linux, so it is caught by exact string compare
        # against a listing rather than by Path.exists().
        folder = self._folder(tmp_path, "M1.jpg")
        report = validate_ground_truth(
            csv_file([row(meal_id="M1", photo_filename="M1.JPG")]),
            known_dish_ids=DISHES,
            photos_dir=folder,
        )
        (problem,) = report.errors
        assert problem.code == "PHOTO_CASE_MISMATCH"
        assert "Windows" in problem.message

    def test_without_a_folder_no_file_is_checked_and_the_report_says_so(self) -> None:
        report = validate_ground_truth(
            csv_file([row(meal_id="M1", photo_filename="absent.jpg")]), known_dish_ids=DISHES
        )
        assert report.problems == ()
        assert "NOT checked" in report.render()

    def test_a_present_file_is_silent(self, tmp_path: Path) -> None:
        folder = self._folder(tmp_path, "M1.jpg")
        assert check([row(meal_id="M1", photo_filename="M1.jpg")], photos_dir=folder) == []


# --------------------------------------------------------------------------------------
# Warnings - implausible, not impossible
# --------------------------------------------------------------------------------------


class TestWarnings:
    def test_a_poor_photo_quality_is_not_a_problem_at_all(self) -> None:
        # Deliberate. The protocol says keep the bad photos: real users take bad photos, and an
        # evaluation set of only good ones overstates accuracy. Nobody should "improve" this.
        for quality in ("dim", "oblique", "occluded", "blurry"):
            assert check([row(meal_id="M1", photo_quality=quality)]) == []

    def test_a_partly_eaten_plate_is_not_a_problem_either(self) -> None:
        assert check([row(meal_id="M1", plate_state="partly_eaten")]) == []

    @pytest.mark.parametrize(
        ("override", "code"),
        [
            ({"carbs_per_100g": "96"}, "CARBS_IMPLAUSIBLY_HIGH"),
            ({"grams_as_served": "1200", "plate_total_g": "1200"}, "COMPONENT_IMPLAUSIBLY_HEAVY"),
            ({"capture_height_cm": ""}, "CAPTURE_HEIGHT_NOT_RECORDED"),
            ({"capture_height_cm": "tall"}, "CAPTURE_HEIGHT_NOT_RECORDED"),
            ({"capture_height_cm": "5"}, "CAPTURE_HEIGHT_IMPLAUSIBLE"),
            ({"capture_height_cm": "200"}, "CAPTURE_HEIGHT_IMPLAUSIBLE"),
        ],
    )
    def test_an_implausible_value_warns_without_failing(
        self, override: dict[str, str], code: str
    ) -> None:
        path = csv_file([row(meal_id="M1", **override)])
        report = validate_ground_truth(path, known_dish_ids=DISHES)
        assert code in [p.code for p in report.warnings]
        assert report.ok, "an implausible value must not block the run"

    def test_a_heavy_plate_warns_above_the_threshold_and_not_at_it(self) -> None:
        def plate(total: str) -> list[str]:
            return check(
                [
                    row(meal_id="M1", grams_as_served="900", plate_total_g=total),
                    row(meal_id="M1", component_name="second", grams_as_served=str(float(total) - 900), plate_total_g=total),
                ]
            )

        assert PLATE_MAX_PLAUSIBLE_G == 1500.0
        assert "PLATE_IMPLAUSIBLY_HEAVY" not in plate("1500")
        assert "PLATE_IMPLAUSIBLY_HEAVY" in plate("1501")

    def test_an_implausible_meal_carb_total_warns(self) -> None:
        # 400 g of component at 80 g/100 g is 320 g of carbohydrate in one meal.
        assert "MEAL_CARBS_IMPLAUSIBLE" in check(
            [row(meal_id="M1", grams_as_served="400", carbs_per_100g="80", plate_total_g="400")]
        )

    def test_a_fake_composition_table_warns_once_rather_than_per_row(self) -> None:
        # Noise is how a report trains people to stop reading it.
        problems = check(
            [
                row(meal_id="M1", composition_source="SYNTHETIC-table", plate_total_g=""),
                row(meal_id="M2", composition_source="SYNTHETIC-table", photo_filename="M2.jpg", plate_total_g=""),
                row(meal_id="M3", composition_source="SYNTHETIC-table", photo_filename="M3.jpg", plate_total_g=""),
            ]
        )
        assert problems.count("SYNTHETIC_SOURCE") == 1

    def test_the_fake_table_warning_names_every_row_it_covers(self) -> None:
        report = validate_ground_truth(
            csv_file(
                [
                    row(meal_id="M1", composition_source="SYNTHETIC-table"),
                    row(meal_id="M2", composition_source="SYNTHETIC-table", photo_filename="M2.jpg"),
                ]
            ),
            known_dish_ids=DISHES,
        )
        synthetic = next(p for p in report.warnings if p.code == "SYNTHETIC_SOURCE")
        assert synthetic.lines == (2, 3)
        assert "2 rows" in synthetic.message

    def test_a_repeated_component_name_in_one_meal_warns(self) -> None:
        problems = check(
            [
                row(meal_id="M1", component_name="khobz loaf", grams_as_served="60", plate_total_g="120"),
                row(meal_id="M1", component_name="khobz loaf", grams_as_served="60", plate_total_g="120"),
            ]
        )
        assert problems == ["DUPLICATE_COMPONENT_NAME"]

    def test_the_suspicious_carb_band_sits_just_under_the_impossible_one(self) -> None:
        assert CARBS_PER_100G_SUSPICIOUS < 100
        assert check([row(meal_id="M1", carbs_per_100g="95")]) == []
        assert check([row(meal_id="M1", carbs_per_100g="95.01")]) == ["CARBS_IMPLAUSIBLY_HIGH"]


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


class TestCLI:
    def test_a_clean_file_exits_zero(self, capsys: pytest.CaptureFixture[str]) -> None:
        path = csv_file([row(meal_id="M1", dish_id="khobz")])
        assert main(["--ground-truth", str(path), "--dishes", str(DATA / "dishes.csv")]) == 0
        assert "No problems found" in capsys.readouterr().out

    def test_warnings_alone_still_exit_zero(self, capsys: pytest.CaptureFixture[str]) -> None:
        # A validator that blocks on suspicion teaches people to bypass it.
        assert (
            main(
                [
                    "--ground-truth",
                    str(DATA / "ground_truth.example.csv"),
                    "--dishes",
                    str(DATA / "dishes.csv"),
                ]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "0 errors" in out
        assert "not blockers" in out

    def test_one_error_exits_one(self, capsys: pytest.CaptureFixture[str]) -> None:
        path = csv_file([row(meal_id="M1", grams_as_served="-5")])
        assert main(["--ground-truth", str(path), "--dishes", str(DATA / "dishes.csv")]) == 1
        assert "not usable as ground truth" in capsys.readouterr().out

    def test_an_unreadable_file_exits_one_rather_than_crashing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = tmp_path / "bad.csv"
        path.write_text("nothing,useful\n1,2\n", encoding="utf-8")
        assert main(["--ground-truth", str(path), "--dishes", str(DATA / "dishes.csv")]) == 1
        assert "missing columns" in capsys.readouterr().err

    def test_a_missing_photo_folder_is_reported_not_ignored(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Silently skipping the photo check because the folder path was mistyped would be the worst
        # outcome: a clean report that checked nothing.
        path = csv_file([row(meal_id="M1")])
        code = main(
            [
                "--ground-truth",
                str(path),
                "--dishes",
                str(DATA / "dishes.csv"),
                "--photos",
                str(tmp_path / "nope"),
            ]
        )
        assert code == 1
        assert "photo folder not found" in capsys.readouterr().err

    def test_the_out_flag_writes_the_report(self, tmp_path: Path) -> None:
        out = tmp_path / "report.txt"
        path = csv_file([row(meal_id="M1")])
        code = main(
            [
                "--ground-truth",
                str(path),
                "--dishes",
                str(DATA / "dishes.csv"),
                "--out",
                str(out),
            ]
        )
        assert code == 0
        assert "No problems found" in out.read_text(encoding="utf-8")

    def test_the_bundled_dish_list_is_the_default(self, capsys: pytest.CaptureFixture[str]) -> None:
        path = csv_file([row(meal_id="M1", dish_id="tartiflette")])
        assert main(["--ground-truth", str(path)]) == 1
        assert "DISH_NOT_IN_LIST" in capsys.readouterr().out


# --------------------------------------------------------------------------------------
# The bundled example file, which the CI job validates
# --------------------------------------------------------------------------------------


class TestBundledExample:
    def test_it_has_no_errors(self) -> None:
        report = validate_ground_truth(
            DATA / "ground_truth.example.csv",
            known_dish_ids=load_dish_ids(DATA / "dishes.csv"),
        )
        assert report.errors == ()

    def test_it_warns_that_it_is_synthetic(self) -> None:
        report = validate_ground_truth(DATA / "ground_truth.example.csv")
        assert "SYNTHETIC_SOURCE" in [p.code for p in report.warnings]

    def test_it_demonstrates_both_plate_total_paths(self) -> None:
        # Some meals weighed everything and state a total; the harira and the tea do not, so they
        # show the warning a collector should expect rather than hiding it.
        report = validate_ground_truth(DATA / "ground_truth.example.csv")
        unrecorded = [p for p in report.warnings if p.code == "PLATE_TOTAL_NOT_RECORDED"]
        assert len(unrecorded) == 2
        assert report.meals == 6
