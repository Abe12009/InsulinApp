"""The database rejects bad data.

Every test here drives raw SQL on purpose: the point is that **PostgreSQL** refuses, not
that the ORM or an application-layer validator refuses. A constraint that only exists in
Python is not a constraint.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from insuliscan_api.models import CONSENT_PURPOSES
from tests.conftest import (
    ENGINE_INPUTS,
    T0,
    insert_audit_entry,
    insert_consent,
    insert_dose_calculation,
    insert_glucose_reading,
    insert_injection,
    insert_meal,
    insert_parameter_set,
    insert_segment,
    insert_user,
    insert_weight_measurement,
)


def rejects(conn: Connection, fragment: str):  # noqa: ANN201 - pytest context manager
    """Expect an IntegrityError whose text mentions `fragment`.

    SQLSTATE 23xxx maps to IntegrityError, which covers CHECK, FK, UNIQUE and EXCLUDE
    violations as well as the plpgsql triggers, which RAISE with 23001/23514 deliberately.
    """
    return pytest.raises(IntegrityError, match=fragment)


# --------------------------------------------------------------------------------------
# Versioned parameters and the 24 h schedule
# --------------------------------------------------------------------------------------


def test_overlapping_schedule_segments_are_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id, with_segment=False)
    insert_segment(conn, set_id, 0, 720)
    with rejects(conn, "ex_parameter_segments_no_overlap"):
        insert_segment(conn, set_id, 600, 1440)


def test_adjacent_segments_do_not_count_as_overlapping(conn: Connection) -> None:
    """[0,720) and [720,1440) touch but do not overlap - int4range is half-open."""
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id, with_segment=False)
    insert_segment(conn, set_id, 0, 720)
    insert_segment(conn, set_id, 720, 1440)


def test_schedule_with_a_gap_is_rejected_at_commit(committing_conn: Connection) -> None:
    user_id = insert_user(committing_conn)
    set_id = insert_parameter_set(committing_conn, user_id, with_segment=False)
    insert_segment(committing_conn, set_id, 0, 720)
    insert_segment(committing_conn, set_id, 780, 1440)  # 60-minute hole
    with rejects(committing_conn, "covers 1380 minutes"):
        committing_conn.commit()


def test_schedule_with_no_segments_at_all_is_rejected_at_commit(
    committing_conn: Connection,
) -> None:
    user_id = insert_user(committing_conn)
    insert_parameter_set(committing_conn, user_id, with_segment=False)
    with rejects(committing_conn, "covers 0 minutes"):
        committing_conn.commit()


def test_a_full_day_schedule_in_several_segments_commits(committing_conn: Connection) -> None:
    user_id = insert_user(committing_conn)
    set_id = insert_parameter_set(committing_conn, user_id, with_segment=False)
    # overnight 22:00-06:00 as two rows, plus daytime
    insert_segment(committing_conn, set_id, 1320, 1440, icr=12, isf=60)
    insert_segment(committing_conn, set_id, 0, 360, icr=12, isf=60)
    insert_segment(committing_conn, set_id, 360, 1320, icr=10, isf=50)
    committing_conn.commit()

    covered = committing_conn.execute(
        text(
            "SELECT sum(upper(day_minutes) - lower(day_minutes)) FROM parameter_segments "
            "WHERE parameter_set_id = :id"
        ),
        {"id": set_id},
    ).scalar()
    assert covered == 1440


@pytest.mark.parametrize(
    ("low", "high"),
    [(-1, 720), (720, 1441), (720, 720)],
    ids=["below midnight", "past 24h", "empty range"],
)
def test_segments_must_lie_inside_the_day(conn: Connection, low: int, high: int) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id, with_segment=False)
    with rejects(conn, "ck_parameter_segments_day_minutes"):
        insert_segment(conn, set_id, low, high)


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("icr", 0.5, "ck_parameter_segments_icr"),
        ("icr", 151, "ck_parameter_segments_icr"),
        ("isf", 4, "ck_parameter_segments_isf"),
        ("isf", 301, "ck_parameter_segments_isf"),
        ("target", 69, "ck_parameter_segments_target_glucose_mgdl"),
        ("target", 181, "ck_parameter_segments_target_glucose_mgdl"),
    ],
)
def test_segment_values_mirror_the_engine_bounds(
    conn: Connection, field: str, value: float, constraint: str
) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id, with_segment=False)
    with rejects(conn, constraint):
        insert_segment(conn, set_id, 0, 1440, **{field: value})


def test_duplicate_parameter_set_version_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_parameter_set(conn, user_id, version=1)
    with rejects(conn, "uq_parameter_sets_user_id_version"):
        insert_parameter_set(conn, user_id, version=1, effective_from=T0.replace(hour=13))


def test_duplicate_parameter_set_effective_from_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_parameter_set(conn, user_id, version=1)
    with rejects(conn, "uq_parameter_sets_user_id_effective_from"):
        insert_parameter_set(conn, user_id, version=2)


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("pen_increment", 0.25, "ck_parameter_sets_pen_increment"),
        ("pen_increment", 2, "ck_parameter_sets_pen_increment"),
        ("iob_duration_minutes", 150, "ck_parameter_sets_iob_duration_minutes"),
        ("iob_duration_minutes", 360, "ck_parameter_sets_iob_duration_minutes"),
        ("iob_model", "exponential", "ck_parameter_sets_iob_model"),
        ("version", 0, "ck_parameter_sets_version"),
    ],
)
def test_parameter_set_values_are_constrained(
    conn: Connection, field: str, value: object, constraint: str
) -> None:
    user_id = insert_user(conn)
    with rejects(conn, constraint):
        insert_parameter_set(conn, user_id, with_segment=False, **{field: value})


# --------------------------------------------------------------------------------------
# dose_calculations: the reproducibility rules
# --------------------------------------------------------------------------------------


def test_missing_engine_version_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, "engine_version"):
        insert_dose_calculation(conn, user_id, set_id, engine_version=None)


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "whitespace"])
def test_blank_engine_version_is_rejected(conn: Connection, blank: str) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, "ck_dose_calculations_engine_version"):
        insert_dose_calculation(conn, user_id, set_id, engine_version=blank)


def test_incomplete_engine_inputs_are_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    partial = {k: v for k, v in ENGINE_INPUTS.items() if k != "penIncrement"}
    with rejects(conn, "ck_dose_calculations_engine_inputs_complete"):
        insert_dose_calculation(conn, user_id, set_id, engine_inputs=partial)


def test_engine_inputs_must_be_a_json_object(conn: Connection) -> None:
    """A JSON array is refused.

    Either `_engine_inputs_object` or `_engine_inputs_complete` can fire here and PostgreSQL
    does not promise an evaluation order - a non-object necessarily fails the required-keys
    check too, so `_object` is belt-and-braces rather than the sole guard. The assertion is
    therefore on the column, not on one constraint name.
    """
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, "ck_dose_calculations_engine_inputs_"):
        insert_dose_calculation(conn, user_id, set_id, engine_inputs=[1, 2, 3])


@pytest.mark.parametrize(
    ("over", "label"),
    [
        ({"outcome": "LOCKOUT", "reason_code": "GLUCOSE_BELOW_HYPO_THRESHOLD"}, "lockout w/ dose"),
        ({"outcome": "REFUSED", "reason_code": "GLUCOSE_READING_STALE"}, "refused w/ dose"),
        ({"outcome": "RECOMMENDATION", "dose_units": None}, "recommendation w/o dose"),
        ({"outcome": "RECOMMENDATION", "breakdown": None}, "recommendation w/o breakdown"),
        ({"outcome": "RECOMMENDATION", "reason_code": "SOMETHING"}, "recommendation w/ reason"),
        ({"outcome": "REQUIRES_HARD_CONFIRMATION"}, "hard confirmation w/o reason"),
        ({"outcome": "LOCKOUT", "dose_units": None, "breakdown": None}, "lockout w/o reason"),
    ],
)
def test_outcome_shape_is_enforced(conn: Connection, over: dict, label: str) -> None:
    """Mirrors the engine's discriminated union: LOCKOUT and REFUSED carry no dose."""
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, "ck_dose_calculations_outcome_shape"):
        insert_dose_calculation(conn, user_id, set_id, **over)


def test_valid_lockout_row_is_accepted(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    dose_id = insert_dose_calculation(
        conn,
        user_id,
        set_id,
        outcome="LOCKOUT",
        reason_code="GLUCOSE_BELOW_HYPO_THRESHOLD",
        dose_units=None,
        breakdown=None,
    )
    stored = conn.execute(
        text("SELECT dose_units, breakdown, reason_code FROM dose_calculations WHERE id = :id"),
        {"id": dose_id},
    ).one()
    assert stored.dose_units is None
    assert stored.breakdown is None
    assert stored.reason_code == "GLUCOSE_BELOW_HYPO_THRESHOLD"


def test_unknown_warning_code_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, "ck_dose_calculations_warnings"):
        conn.execute(
            text(
                "INSERT INTO dose_calculations (id, user_id, parameter_set_id, engine_version, "
                "engine_inputs, iob_model, iob_subtraction_policy, iob_duration_minutes, "
                "outcome, dose_units, breakdown, warnings, calculated_at) "
                "VALUES (:id, :user_id, :set_id, '0.0.0', CAST(:inputs AS jsonb), 'bilinear', "
                "'correction_only', 240, 'RECOMMENDATION', 7.5, CAST('{}' AS jsonb), "
                "ARRAY['NOT_A_REAL_WARNING'], :now)"
            ),
            {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "set_id": set_id,
                "inputs": json.dumps(ENGINE_INPUTS),
                "now": T0,
            },
        )


def test_known_warning_code_is_accepted(conn: Connection) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    dose_id = insert_dose_calculation(
        conn, user_id, set_id, warnings=["BELOW_TARGET_WITH_IOB"]
    )
    stored = conn.execute(
        text("SELECT warnings FROM dose_calculations WHERE id = :id"), {"id": dose_id}
    ).scalar()
    assert stored == ["BELOW_TARGET_WITH_IOB"]


@pytest.mark.parametrize(
    ("over", "constraint"),
    [
        ({"outcome": "SOMETHING_ELSE"}, "ck_dose_calculations_outcome"),
        ({"dose_units": -1}, "ck_dose_calculations_dose_units"),
        ({"dose_units": 101}, "ck_dose_calculations_dose_units"),
        ({"iob_duration_minutes": 100}, "ck_dose_calculations_iob_duration_minutes"),
        ({"iob_model": "guesswork"}, "ck_dose_calculations_iob_model"),
    ],
)
def test_dose_calculation_values_are_constrained(
    conn: Connection, over: dict, constraint: str
) -> None:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id)
    with rejects(conn, constraint):
        insert_dose_calculation(conn, user_id, set_id, **over)


# --------------------------------------------------------------------------------------
# injections
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("units", [-1, 0, "-0.5", 101], ids=["negative", "zero", "neg half", "over max"])
def test_implausible_injection_units_are_rejected(conn: Connection, units: object) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_injections_units"):
        insert_injection(conn, user_id, units=units)


def test_unknown_body_site_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_injections_body_site"):
        insert_injection(conn, user_id, body_site="left_earlobe")


def test_half_a_body_map_coordinate_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_injections_body_map_complete"):
        insert_injection(conn, user_id, body_map_x="0.5")


def test_an_injection_may_exist_without_a_dose_calculation(conn: Connection) -> None:
    """Injecting without asking the app first is a legitimate flow."""
    user_id = insert_user(conn)
    injection_id = insert_injection(conn, user_id)
    linked = conn.execute(
        text("SELECT dose_calculation_id FROM injections WHERE id = :id"), {"id": injection_id}
    ).scalar()
    assert linked is None


# --------------------------------------------------------------------------------------
# glucose_readings
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [9, 1001], ids=["too low", "too high"])
def test_implausible_glucose_is_rejected(conn: Connection, value: int) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_glucose_readings_value_mgdl"):
        insert_glucose_reading(conn, user_id, value_mgdl=value, entered_value=value)


def test_glucose_storage_accepts_values_the_engine_would_refuse(conn: Connection) -> None:
    """Record what the meter said; let the engine refuse to dose on it (engine range 20-600)."""
    user_id = insert_user(conn)
    insert_glucose_reading(conn, user_id, value_mgdl=15, entered_value=15)
    insert_glucose_reading(conn, user_id, value_mgdl=700, entered_value=700)


def test_mgdl_entry_must_match_the_canonical_value(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_glucose_readings_mgdl_entry_matches"):
        insert_glucose_reading(conn, user_id, value_mgdl=180, entered_value=10, entered_unit="mg_dl")


def test_mmol_entry_keeps_both_the_original_and_the_conversion(conn: Connection) -> None:
    user_id = insert_user(conn)
    reading_id = insert_glucose_reading(
        conn, user_id, value_mgdl=180, entered_value="10.0", entered_unit="mmol_l"
    )
    stored = conn.execute(
        text("SELECT value_mgdl, entered_value, entered_unit FROM glucose_readings WHERE id = :id"),
        {"id": reading_id},
    ).one()
    assert (float(stored.value_mgdl), float(stored.entered_value)) == (180.0, 10.0)
    assert stored.entered_unit == "mmol_l"


def test_only_a_cgm_may_report_trend(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_glucose_readings_trend_requires_cgm"):
        insert_glucose_reading(conn, user_id, source="manual", trend_arrow="rising")


def test_a_cgm_reading_may_report_trend(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_glucose_reading(
        conn, user_id, source="cgm", trend_arrow="rising", trend_mgdl_per_min="2.5"
    )


# --------------------------------------------------------------------------------------
# meals
# --------------------------------------------------------------------------------------


def test_a_cv_estimate_requires_the_model_version(conn: Connection) -> None:
    """An estimate whose model is unknown is not reproducible."""
    user_id = insert_user(conn)
    with rejects(conn, "ck_meals_cv_estimate_needs_model"):
        insert_meal(conn, user_id, cv_estimated_carbs_g=55)


def test_half_a_photo_reference_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_meals_photo_reference_complete"):
        insert_meal(conn, user_id, photo_object_key="meals/abc.jpg")


def test_negative_confirmed_carbs_are_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_meals_confirmed_carbs_g"):
        insert_meal(conn, user_id, confirmed_carbs_g=-1)


@pytest.mark.parametrize(
    ("cv_estimate", "confirmed", "expected"),
    [(60, 60, False), (55, 60, True), (None, 60, True)],
    ids=["accepted the estimate", "edited the estimate", "no estimate at all"],
)
def test_manual_override_is_derived_by_the_database(
    conn: Connection, cv_estimate: object, confirmed: object, expected: bool
) -> None:
    user_id = insert_user(conn)
    extra = {"cv_model_version": "carbnet-0.1"} if cv_estimate is not None else {}
    meal_id = insert_meal(
        conn, user_id, cv_estimated_carbs_g=cv_estimate, confirmed_carbs_g=confirmed, **extra
    )
    stored = conn.execute(
        text("SELECT manual_override FROM meals WHERE id = :id"), {"id": meal_id}
    ).scalar()
    assert stored is expected


# --------------------------------------------------------------------------------------
# weight_change_prompts: the 3% rule
# --------------------------------------------------------------------------------------


def _prompt(conn: Connection, baseline: float, current: float, **over: object) -> uuid.UUID:
    user_id = over.pop("user_id", None) or insert_user(conn)
    baseline_id = insert_weight_measurement(conn, user_id, baseline)
    current_id = over.pop("current_measurement_id", None) or insert_weight_measurement(
        conn, user_id, current
    )
    prompt_id = uuid.uuid4()
    params = {
        "id": prompt_id,
        "user_id": user_id,
        "triggered_at": T0,
        "baseline_measurement_id": baseline_id,
        "current_measurement_id": current_id,
        "baseline_weight_kg": baseline,
        "current_weight_kg": current,
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(
        text(f"INSERT INTO weight_change_prompts ({columns}) VALUES ({placeholders})"), params
    )
    return prompt_id


def test_a_change_below_three_percent_cannot_be_a_prompt(conn: Connection) -> None:
    with rejects(conn, "ck_weight_change_prompts_three_percent_rule"):
        _prompt(conn, baseline=80, current=81.6)  # 2%


@pytest.mark.parametrize(
    ("baseline", "current", "expected_pct"),
    [(80, 82.4, 3.0), (80, 77.6, -3.0), (80, 90, 12.5)],
    ids=["gain of exactly 3%", "loss of exactly 3%", "large gain"],
)
def test_the_three_percent_rule_accepts_and_computes_the_change(
    conn: Connection, baseline: float, current: float, expected_pct: float
) -> None:
    prompt_id = _prompt(conn, baseline, current)
    stored = conn.execute(
        text("SELECT change_pct, response FROM weight_change_prompts WHERE id = :id"),
        {"id": prompt_id},
    ).one()
    assert float(stored.change_pct) == pytest.approx(expected_pct, abs=1e-4)
    assert stored.response == "pending"


def test_a_response_requires_a_response_timestamp(conn: Connection) -> None:
    with rejects(conn, "ck_weight_change_prompts_responded_at"):
        _prompt(conn, 80, 90, response="acknowledged")


def test_parameters_updated_requires_the_resulting_parameter_set(conn: Connection) -> None:
    with rejects(conn, "ck_weight_change_prompts_resulting_parameter_set"):
        _prompt(conn, 80, 90, response="parameters_updated", responded_at=T0)


def test_baseline_and_current_measurement_must_differ(conn: Connection) -> None:
    user_id = insert_user(conn)
    measurement_id = insert_weight_measurement(conn, user_id, 80)
    with rejects(conn, "ck_weight_change_prompts_distinct_measurements"):
        _prompt(
            conn,
            80,
            90,
            user_id=user_id,
            baseline_measurement_id=measurement_id,
            current_measurement_id=measurement_id,
        )


def test_a_prompt_response_may_be_filled_in_later(conn: Connection) -> None:
    """Unlike the clinical tables, this one is mutable - the response arrives later."""
    prompt_id = _prompt(conn, 80, 90)
    conn.execute(
        text(
            "UPDATE weight_change_prompts SET response = 'dismissed', responded_at = :now "
            "WHERE id = :id"
        ),
        {"id": prompt_id, "now": T0},
    )
    stored = conn.execute(
        text("SELECT response, updated_at > created_at AS touched FROM weight_change_prompts "
             "WHERE id = :id"),
        {"id": prompt_id},
    ).one()
    assert stored.response == "dismissed"
    assert stored.touched is True


# --------------------------------------------------------------------------------------
# consents
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("purpose", list(CONSENT_PURPOSES))
def test_every_documented_consent_purpose_is_accepted(conn: Connection, purpose: str) -> None:
    user_id = insert_user(conn)
    insert_consent(conn, user_id, purpose=purpose)


def test_an_unknown_consent_purpose_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_consents_purpose"):
        insert_consent(conn, user_id, purpose="selling_it_to_advertisers")


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "whitespace"])
def test_a_consent_without_its_text_version_is_rejected(conn: Connection, blank: str) -> None:
    """A consent whose wording is unknown cannot be evidence of anything."""
    user_id = insert_user(conn)
    with rejects(conn, "ck_consents_text_version"):
        insert_consent(conn, user_id, consent_text_version=blank)


def test_an_unknown_consent_locale_is_rejected(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "ck_consents_text_locale"):
        insert_consent(conn, user_id, consent_text_locale="de-DE")


def test_granted_is_required(conn: Connection) -> None:
    user_id = insert_user(conn)
    with rejects(conn, "granted"):
        insert_consent(conn, user_id, granted=None)


def test_a_consent_row_cannot_correct_itself(conn: Connection) -> None:
    user_id = insert_user(conn)
    consent_id = uuid.uuid4()
    with rejects(conn, "ck_consents_not_self_correction"):
        insert_consent(conn, user_id, id=consent_id, correction_of_id=consent_id)


def test_withdrawal_does_not_need_a_correction_reference(conn: Connection) -> None:
    """A withdrawal is a new decision, not a correction of the grant."""
    user_id = insert_user(conn)
    insert_consent(conn, user_id, granted=True)
    withdrawal = insert_consent(conn, user_id, granted=False, decided_at=T0.replace(hour=13))
    stored = conn.execute(
        text("SELECT granted, correction_of_id FROM consents WHERE id = :id"),
        {"id": withdrawal},
    ).one()
    assert stored.granted is False
    assert stored.correction_of_id is None


# --------------------------------------------------------------------------------------
# Append-only
# --------------------------------------------------------------------------------------

Factory = Callable[[Connection], uuid.UUID]


def _seed_weight(conn: Connection) -> uuid.UUID:
    return insert_weight_measurement(conn, insert_user(conn), 80)


def _seed_parameter_set(conn: Connection) -> uuid.UUID:
    return insert_parameter_set(conn, insert_user(conn))


def _seed_segment(conn: Connection) -> uuid.UUID:
    user_id = insert_user(conn)
    set_id = insert_parameter_set(conn, user_id, with_segment=False)
    return insert_segment(conn, set_id, 0, 1440)


def _seed_reading(conn: Connection) -> uuid.UUID:
    return insert_glucose_reading(conn, insert_user(conn))


def _seed_meal(conn: Connection) -> uuid.UUID:
    return insert_meal(conn, insert_user(conn))


def _seed_dose(conn: Connection) -> uuid.UUID:
    user_id = insert_user(conn)
    return insert_dose_calculation(conn, user_id, insert_parameter_set(conn, user_id))


def _seed_injection(conn: Connection) -> uuid.UUID:
    return insert_injection(conn, insert_user(conn))


def _seed_consent(conn: Connection) -> uuid.UUID:
    return insert_consent(conn, insert_user(conn))


APPEND_ONLY_CASES: dict[str, tuple[Factory, str]] = {
    "weight_measurements": (_seed_weight, "source = 'clinic'"),
    "parameter_sets": (_seed_parameter_set, "created_by = 'clinician'"),
    "parameter_segments": (_seed_segment, "icr = 11"),
    "glucose_readings": (_seed_reading, "source = 'meter'"),
    "meals": (_seed_meal, "confirmed_carbs_g = 99"),
    "dose_calculations": (_seed_dose, "engine_version = '9.9.9'"),
    "injections": (_seed_injection, "units = 1"),
    "consents": (_seed_consent, "granted = false"),
}


@pytest.mark.parametrize(("table", "case"), APPEND_ONLY_CASES.items(), ids=APPEND_ONLY_CASES)
def test_append_only_tables_refuse_updates(
    conn: Connection, table: str, case: tuple[Factory, str]
) -> None:
    factory, assignment = case
    row_id = factory(conn)
    with rejects(conn, "append-only"):
        conn.execute(
            text(f"UPDATE {table} SET {assignment} WHERE id = :id"), {"id": row_id}
        )


@pytest.mark.parametrize(("table", "case"), APPEND_ONLY_CASES.items(), ids=APPEND_ONLY_CASES)
def test_append_only_tables_refuse_deletes(
    conn: Connection, table: str, case: tuple[Factory, str]
) -> None:
    factory, _ = case
    row_id = factory(conn)
    with rejects(conn, "append-only"):
        conn.execute(text(f"DELETE FROM {table} WHERE id = :id"), {"id": row_id})


def test_audit_log_refuses_updates(conn: Connection) -> None:
    insert_audit_entry(conn)
    with rejects(conn, "append-only"):
        conn.execute(text("UPDATE audit_log SET action = 'tampered'"))


def test_audit_log_refuses_deletes(conn: Connection) -> None:
    # One rejection per test: the first failure aborts the transaction, so a second
    # statement on the same connection would raise InFailedSqlTransaction instead.
    insert_audit_entry(conn)
    with rejects(conn, "append-only"):
        conn.execute(text("DELETE FROM audit_log"))


def test_a_correction_is_a_new_row_pointing_at_the_original(conn: Connection) -> None:
    """The supported way to fix history."""
    user_id = insert_user(conn)
    original = insert_glucose_reading(conn, user_id, value_mgdl=180, entered_value=180)
    corrected = insert_glucose_reading(
        conn, user_id, value_mgdl=128, entered_value=128, correction_of_id=original
    )
    rows = conn.execute(
        text(
            "SELECT id, value_mgdl, correction_of_id FROM glucose_readings "
            "WHERE user_id = :user_id ORDER BY value_mgdl"
        ),
        {"user_id": user_id},
    ).all()
    assert [r.id for r in rows] == [corrected, original]
    assert rows[0].correction_of_id == original
    assert rows[1].correction_of_id is None


def test_a_row_cannot_correct_itself(conn: Connection) -> None:
    user_id = insert_user(conn)
    reading_id = uuid.uuid4()
    with rejects(conn, "ck_glucose_readings_not_self_correction"):
        insert_glucose_reading(conn, user_id, id=reading_id, correction_of_id=reading_id)


def test_profiles_are_mutable(conn: Connection) -> None:
    """Not every table is append-only: demographics change, and changes go to audit_log."""
    user_id = insert_user(conn)
    conn.execute(
        text(
            "INSERT INTO profiles (user_id, sex, birth_date, height_cm) "
            "VALUES (:user_id, 'female', DATE '1990-05-17', 168)"
        ),
        {"user_id": user_id},
    )
    conn.execute(
        text("UPDATE profiles SET height_cm = 169 WHERE user_id = :user_id"), {"user_id": user_id}
    )
    stored = conn.execute(
        text("SELECT height_cm, updated_at > created_at AS touched FROM profiles "
             "WHERE user_id = :user_id"),
        {"user_id": user_id},
    ).one()
    assert float(stored.height_cm) == 169.0
    assert stored.touched is True


# --------------------------------------------------------------------------------------
# Erasure (GDPR Art. 17 / Law 09-08) - the one deliberate hole in append-only
# --------------------------------------------------------------------------------------


def test_deleting_a_user_is_blocked_without_the_erasure_flag(
    committing_conn: Connection,
) -> None:
    """Since 0002 this fails at the erasure trigger on `users` with insufficient_privilege,
    rather than at a child table with restrict_violation - the gate moved earlier and now
    covers childless users too. Role-level enforcement is in test_erasure.py."""
    user_id = insert_user(committing_conn)
    insert_glucose_reading(committing_conn, user_id)
    committing_conn.commit()

    with pytest.raises(ProgrammingError, match="requires SET LOCAL insuliscan.allow_erasure"):
        committing_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


def test_erasure_flag_lets_the_cascade_run_and_keeps_a_pseudonymised_audit_trail(
    committing_conn: Connection,
) -> None:
    user_id = insert_user(committing_conn)
    set_id = insert_parameter_set(committing_conn, user_id)
    reading_id = insert_glucose_reading(committing_conn, user_id)
    meal_id = insert_meal(committing_conn, user_id)
    dose_id = insert_dose_calculation(
        committing_conn,
        user_id,
        set_id,
        glucose_reading_id=reading_id,
        meal_id=meal_id,
    )
    insert_injection(committing_conn, user_id, dose_calculation_id=dose_id)
    insert_weight_measurement(committing_conn, user_id, 80)
    insert_audit_entry(
        committing_conn, actor_user_id=user_id, actor_pseudonym="sha256:abc123", action="login"
    )
    committing_conn.commit()

    committing_conn.execute(text("SET LOCAL insuliscan.allow_erasure = 'on'"))
    committing_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
    committing_conn.commit()

    for table in (
        "parameter_sets",
        "parameter_segments",
        "glucose_readings",
        "meals",
        "dose_calculations",
        "injections",
        "weight_measurements",
    ):
        remaining = committing_conn.execute(
            text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
        ).scalar()
        assert remaining == 0, f"{table} still holds rows after erasure"

    audit = committing_conn.execute(
        text(
            "SELECT actor_user_id, actor_pseudonym, action FROM audit_log "
            "WHERE action = 'login'"
        )
    ).one()
    assert audit.actor_user_id is None
    assert audit.actor_pseudonym == "sha256:abc123"

    # Since 0002 the erasure itself is audited by the database, not just the prior activity.
    erase = committing_conn.execute(
        text("SELECT row_id, before, after FROM audit_log WHERE action = 'erase_user'")
    ).one()
    assert erase.row_id == user_id
    assert (erase.before, erase.after) == (None, None)
