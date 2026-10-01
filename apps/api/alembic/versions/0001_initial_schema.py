"""Initial schema: identity, versioned parameters, append-only clinical events, audit log.

Revision ID: 0001
Revises:
Create Date: 2026-10-01

Written as explicit SQL rather than op.create_table() calls. The schema leans on
PostgreSQL features that Alembic's Python API cannot express cleanly - an exclusion
constraint, a deferred constraint trigger, generated columns, an append-only trigger - and a
single readable DDL script is reviewable by someone who knows SQL but not Alembic.

PROTOTYPE - synthetic data only. Not validated for real clinical use.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


# --------------------------------------------------------------------------------------
# Shared machinery
# --------------------------------------------------------------------------------------

FUNCTIONS = """
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Append-only enforcement. Clinical history is corrected by INSERTing a new row that
-- points at the original through correction_of_id, never by editing or deleting the
-- original.
--
-- The one escape hatch is erasure (GDPR Art. 17 / Law 09-08): the erasure procedure sets
--     SET LOCAL insuliscan.allow_erasure = 'on';
-- for the duration of its transaction, which lets the ON DELETE CASCADE from users run.
-- Nothing else may set it. See docs/data-protection.md.
CREATE FUNCTION forbid_update_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('insuliscan.allow_erasure', true) = 'on' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION
        'table % is append-only: % is not permitted (insert a correcting row instead)',
        TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'restrict_violation';
END;
$$;

-- A daily ICR/ISF/target schedule must cover all 1440 minutes of the day. The exclusion
-- constraint on parameter_segments already makes overlaps impossible, so with every
-- segment inside [0,1440] a total width of exactly 1440 means full coverage with no gaps.
--
-- Deferred to COMMIT so that a schedule can be inserted one segment at a time inside one
-- transaction. Fires from both tables, so a parameter_set with no segments at all is
-- caught too.
CREATE FUNCTION check_parameter_set_coverage() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    target_set uuid;
    covered integer;
BEGIN
    IF TG_TABLE_NAME = 'parameter_sets' THEN
        target_set := NEW.id;
    ELSE
        target_set := NEW.parameter_set_id;
    END IF;

    SELECT coalesce(sum(upper(day_minutes) - lower(day_minutes)), 0)
      INTO covered
      FROM parameter_segments
     WHERE parameter_set_id = target_set;

    IF covered <> 1440 THEN
        RAISE EXCEPTION
            'parameter_set % covers % minutes of the day, must cover exactly 1440',
            target_set, covered
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;

-- clock_timestamp(), not now(): now() is the TRANSACTION start time, so a row inserted and
-- updated in one transaction would end up with updated_at = created_at and the column would
-- say nothing. clock_timestamp() is the real wall clock, and is always >= now() within a
-- transaction, so updated_at can never predate created_at.
CREATE FUNCTION set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;
"""


# --------------------------------------------------------------------------------------
# Identity
# --------------------------------------------------------------------------------------

IDENTITY = """
CREATE TABLE users (
    id                     uuid        PRIMARY KEY,
    auth_subject           text        NOT NULL,
    email                  text        NOT NULL,
    locale                 text        NOT NULL DEFAULT 'fr-MA',
    preferred_glucose_unit text        NOT NULL DEFAULT 'mg_dl',
    created_at             timestamptz NOT NULL DEFAULT now(),
    -- Set when the user asks to be erased. The erasure job then deletes the row, which
    -- cascades to every clinical table. This column is the request, not the deletion.
    erasure_requested_at   timestamptz,

    CONSTRAINT uq_users_auth_subject UNIQUE (auth_subject),
    CONSTRAINT uq_users_email UNIQUE (email),
    CONSTRAINT ck_users_email_nonempty CHECK (length(btrim(email)) > 0),
    CONSTRAINT ck_users_locale CHECK (length(locale) BETWEEN 2 AND 16),
    CONSTRAINT ck_users_preferred_glucose_unit
        CHECK (preferred_glucose_unit IN ('mg_dl', 'mmol_l'))
);

CREATE TABLE profiles (
    user_id        uuid        PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    sex            text        NOT NULL,
    birth_date     date        NOT NULL,
    height_cm      numeric(5, 2) NOT NULL,
    diabetes_type  text,
    diagnosed_on   date,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT ck_profiles_sex CHECK (sex IN ('female', 'male', 'other', 'undisclosed')),
    -- "not in the future" cannot be a CHECK: now() is not immutable. Application rule.
    CONSTRAINT ck_profiles_birth_date CHECK (birth_date >= DATE '1900-01-01'),
    CONSTRAINT ck_profiles_height_cm CHECK (height_cm BETWEEN 30 AND 250),
    CONSTRAINT ck_profiles_diabetes_type
        CHECK (diabetes_type IS NULL OR diabetes_type IN ('type_1', 'type_2', 'other'))
);

CREATE TRIGGER trg_profiles_updated_at
    BEFORE UPDATE ON profiles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE weight_measurements (
    id                   uuid          PRIMARY KEY,
    user_id              uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    weight_kg            numeric(5, 2) NOT NULL,
    measured_at          timestamptz   NOT NULL,
    source               text          NOT NULL,
    device_id            text,
    client_clock_skew_ms bigint,
    received_at          timestamptz   NOT NULL DEFAULT now(),
    correction_of_id     uuid          REFERENCES weight_measurements (id) ON DELETE CASCADE,

    CONSTRAINT ck_weight_measurements_weight_kg CHECK (weight_kg BETWEEN 2 AND 500),
    CONSTRAINT ck_weight_measurements_source
        CHECK (source IN ('manual', 'scale', 'clinic')),
    CONSTRAINT ck_weight_measurements_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_weight_measurements_user_id_measured_at
    ON weight_measurements (user_id, measured_at DESC);
CREATE INDEX ix_weight_measurements_user_id_received_at
    ON weight_measurements (user_id, received_at);
CREATE INDEX ix_weight_measurements_correction_of_id
    ON weight_measurements (correction_of_id) WHERE correction_of_id IS NOT NULL;
"""


# --------------------------------------------------------------------------------------
# Versioned therapy parameters
# --------------------------------------------------------------------------------------

PARAMETERS = """
-- Immutable, versioned. Changing an ICR/ISF/target/pen increment creates a NEW set, so any
-- past dose can be traced to the settings in force when it was suggested. There is no
-- effective_until: closing a row would be an UPDATE. The set active at time T is the one
-- with the greatest effective_from <= T, and every dose_calculation also records its
-- parameter_set_id outright.
--
-- pen_increment, insulin_type and the IOB settings live here, not in the profile: they are
-- dosing inputs, so they must be versioned with the schedule.
CREATE TABLE parameter_sets (
    id                             uuid          PRIMARY KEY,
    user_id                        uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    version                        integer       NOT NULL,
    effective_from                 timestamptz   NOT NULL,
    insulin_type                   text          NOT NULL,
    pen_increment                  numeric(2, 1) NOT NULL,
    iob_duration_minutes           integer       NOT NULL,
    iob_model                      text          NOT NULL DEFAULT 'bilinear',
    iob_subtraction_policy         text          NOT NULL DEFAULT 'correction_only',
    hypo_threshold_mgdl            numeric(5, 1) NOT NULL DEFAULT 70,
    soft_cap_units                 numeric(5, 2) NOT NULL DEFAULT 15,
    max_activity_reduction_percent integer       NOT NULL DEFAULT 50,
    created_by                     text          NOT NULL,
    change_reason                  text,
    supersedes_id                  uuid          REFERENCES parameter_sets (id) ON DELETE CASCADE,
    created_at                     timestamptz   NOT NULL DEFAULT now(),

    CONSTRAINT uq_parameter_sets_user_id_version UNIQUE (user_id, version),
    CONSTRAINT uq_parameter_sets_user_id_effective_from UNIQUE (user_id, effective_from),
    CONSTRAINT ck_parameter_sets_version CHECK (version > 0),
    CONSTRAINT ck_parameter_sets_insulin_type CHECK (insulin_type IN (
        'rapid_aspart', 'rapid_lispro', 'rapid_glulisine', 'regular_human', 'other')),
    -- Mirrors the engine's own accepted values (packages/dosing-engine LIMITS).
    CONSTRAINT ck_parameter_sets_pen_increment CHECK (pen_increment IN (0.5, 1.0)),
    CONSTRAINT ck_parameter_sets_iob_duration_minutes
        CHECK (iob_duration_minutes BETWEEN 180 AND 300),
    CONSTRAINT ck_parameter_sets_iob_model CHECK (iob_model IN ('bilinear', 'linear')),
    CONSTRAINT ck_parameter_sets_iob_subtraction_policy
        CHECK (iob_subtraction_policy IN ('correction_only')),
    CONSTRAINT ck_parameter_sets_hypo_threshold_mgdl
        CHECK (hypo_threshold_mgdl BETWEEN 50 AND 90),
    CONSTRAINT ck_parameter_sets_soft_cap_units CHECK (soft_cap_units BETWEEN 1 AND 50),
    CONSTRAINT ck_parameter_sets_max_activity_reduction_percent
        CHECK (max_activity_reduction_percent BETWEEN 0 AND 50),
    CONSTRAINT ck_parameter_sets_created_by
        CHECK (created_by IN ('user', 'clinician', 'system')),
    CONSTRAINT ck_parameter_sets_not_self_superseding
        CHECK (supersedes_id IS NULL OR supersedes_id <> id)
);

CREATE INDEX ix_parameter_sets_user_id_effective_from
    ON parameter_sets (user_id, effective_from DESC);

-- A time-of-day segment of a schedule, as minutes from local midnight in [0, 1440).
-- int4range rather than a time range: exact integer arithmetic for the coverage check, and
-- no DST or time-type gist complications. A 22:00-06:00 band is TWO rows,
-- [1320,1440) and [0,360).
CREATE TABLE parameter_segments (
    id                  uuid          PRIMARY KEY,
    parameter_set_id    uuid          NOT NULL REFERENCES parameter_sets (id) ON DELETE CASCADE,
    day_minutes         int4range     NOT NULL,
    icr                 numeric(5, 2) NOT NULL,
    isf                 numeric(5, 2) NOT NULL,
    target_glucose_mgdl numeric(5, 1) NOT NULL,

    CONSTRAINT ck_parameter_segments_day_minutes CHECK (
        NOT isempty(day_minutes)
        AND lower(day_minutes) >= 0
        AND upper(day_minutes) <= 1440
    ),
    CONSTRAINT ck_parameter_segments_icr CHECK (icr BETWEEN 1 AND 150),
    CONSTRAINT ck_parameter_segments_isf CHECK (isf BETWEEN 5 AND 300),
    CONSTRAINT ck_parameter_segments_target_glucose_mgdl
        CHECK (target_glucose_mgdl BETWEEN 70 AND 180),
    -- No two segments of one schedule may overlap.
    CONSTRAINT ex_parameter_segments_no_overlap EXCLUDE USING gist (
        parameter_set_id WITH =, day_minutes WITH &&)
);

CREATE INDEX ix_parameter_segments_parameter_set_id
    ON parameter_segments (parameter_set_id);

CREATE CONSTRAINT TRIGGER trg_parameter_segments_coverage
    AFTER INSERT ON parameter_segments
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_parameter_set_coverage();

CREATE CONSTRAINT TRIGGER trg_parameter_sets_coverage
    AFTER INSERT ON parameter_sets
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_parameter_set_coverage();
"""


# --------------------------------------------------------------------------------------
# Clinical events (append-only)
# --------------------------------------------------------------------------------------

EVENTS = """
-- measured_at is the DEVICE clock; received_at is the server's. They are never conflated:
-- the engine cannot detect a wrong device clock (dosing-engine SR-16), so the server keeps
-- both plus the client's own estimate of its skew, making a bad clock auditable later.
CREATE TABLE glucose_readings (
    id                   uuid          PRIMARY KEY,
    user_id              uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    value_mgdl           numeric(5, 1) NOT NULL,
    -- What the user actually typed, in the unit they typed it in. Kept alongside the
    -- canonical mg/dL value so a unit-conversion bug is detectable after the fact.
    entered_value        numeric(6, 2) NOT NULL,
    entered_unit         text          NOT NULL,
    source               text          NOT NULL,
    trend_mgdl_per_min   numeric(4, 2),
    trend_arrow          text,
    sensor_serial        text,
    measured_at          timestamptz   NOT NULL,
    device_id            text,
    client_clock_skew_ms bigint,
    received_at          timestamptz   NOT NULL DEFAULT now(),
    correction_of_id     uuid          REFERENCES glucose_readings (id) ON DELETE CASCADE,

    -- Storage is deliberately WIDER than the engine's 20-600 accepted range: record what
    -- the meter said, and let the engine refuse to dose on it.
    CONSTRAINT ck_glucose_readings_value_mgdl CHECK (value_mgdl BETWEEN 10 AND 1000),
    CONSTRAINT ck_glucose_readings_entered_value CHECK (entered_value > 0),
    CONSTRAINT ck_glucose_readings_entered_unit
        CHECK (entered_unit IN ('mg_dl', 'mmol_l')),
    CONSTRAINT ck_glucose_readings_mgdl_entry_matches
        CHECK (entered_unit <> 'mg_dl' OR entered_value = value_mgdl),
    CONSTRAINT ck_glucose_readings_source CHECK (source IN ('manual', 'cgm', 'meter')),
    CONSTRAINT ck_glucose_readings_trend_mgdl_per_min
        CHECK (trend_mgdl_per_min IS NULL OR trend_mgdl_per_min BETWEEN -20 AND 20),
    CONSTRAINT ck_glucose_readings_trend_arrow CHECK (trend_arrow IS NULL OR trend_arrow IN (
        'rising_fast', 'rising', 'flat', 'falling', 'falling_fast')),
    -- Only a CGM reports trend.
    CONSTRAINT ck_glucose_readings_trend_requires_cgm CHECK (
        source = 'cgm' OR (trend_mgdl_per_min IS NULL AND trend_arrow IS NULL)),
    CONSTRAINT ck_glucose_readings_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_glucose_readings_user_id_measured_at
    ON glucose_readings (user_id, measured_at DESC);
CREATE INDEX ix_glucose_readings_user_id_received_at
    ON glucose_readings (user_id, received_at);
CREATE INDEX ix_glucose_readings_correction_of_id
    ON glucose_readings (correction_of_id) WHERE correction_of_id IS NOT NULL;

-- A meal row is written ONCE, at confirmation. Drafts live on the device, which keeps this
-- table append-only while still recording the CV estimate and the confirmed value side by
-- side. manual_override is derived, not asserted by the client.
CREATE TABLE meals (
    id                    uuid          PRIMARY KEY,
    user_id               uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    eaten_at              timestamptz   NOT NULL,
    description           text,
    photo_bucket          text,
    photo_object_key      text,
    photo_sha256          bytea,
    cv_estimated_carbs_g  numeric(6, 2),
    cv_model_version      text,
    cv_confidence         numeric(4, 3),
    confirmed_carbs_g     numeric(6, 2) NOT NULL,
    confirmed_at          timestamptz   NOT NULL,
    manual_override       boolean       NOT NULL
        GENERATED ALWAYS AS (confirmed_carbs_g IS DISTINCT FROM cv_estimated_carbs_g) STORED,
    protein_g             numeric(6, 2),
    fat_g                 numeric(6, 2),
    fiber_g               numeric(6, 2),
    calories_kcal         numeric(7, 2),
    device_id             text,
    client_clock_skew_ms  bigint,
    received_at           timestamptz   NOT NULL DEFAULT now(),
    correction_of_id      uuid          REFERENCES meals (id) ON DELETE CASCADE,

    CONSTRAINT ck_meals_confirmed_carbs_g CHECK (confirmed_carbs_g >= 0),
    CONSTRAINT ck_meals_cv_estimated_carbs_g
        CHECK (cv_estimated_carbs_g IS NULL OR cv_estimated_carbs_g >= 0),
    CONSTRAINT ck_meals_cv_confidence
        CHECK (cv_confidence IS NULL OR cv_confidence BETWEEN 0 AND 1),
    -- An estimate without the model that produced it is not reproducible.
    CONSTRAINT ck_meals_cv_estimate_needs_model
        CHECK (cv_estimated_carbs_g IS NULL OR cv_model_version IS NOT NULL),
    CONSTRAINT ck_meals_photo_reference_complete
        CHECK ((photo_bucket IS NULL) = (photo_object_key IS NULL)),
    CONSTRAINT ck_meals_photo_sha256_length
        CHECK (photo_sha256 IS NULL OR octet_length(photo_sha256) = 32),
    CONSTRAINT ck_meals_nutrients_non_negative CHECK (
        coalesce(protein_g, 0) >= 0
        AND coalesce(fat_g, 0) >= 0
        AND coalesce(fiber_g, 0) >= 0
        AND coalesce(calories_kcal, 0) >= 0
    ),
    CONSTRAINT ck_meals_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_meals_user_id_eaten_at ON meals (user_id, eaten_at DESC);
CREATE INDEX ix_meals_user_id_received_at ON meals (user_id, received_at);
CREATE INDEX ix_meals_correction_of_id
    ON meals (correction_of_id) WHERE correction_of_id IS NOT NULL;

-- The reproducibility table. Everything needed to re-run the on-device engine years later
-- and get the same answer: its exact inputs, its version, the IOB model and policy in
-- force, the breakdown and warnings it returned, and the outcome variant.
--
-- The server stores this. It never produces it.
CREATE TABLE dose_calculations (
    id                     uuid          PRIMARY KEY,
    user_id                uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    parameter_set_id       uuid          NOT NULL REFERENCES parameter_sets (id) ON DELETE CASCADE,
    engine_version         text          NOT NULL,
    engine_inputs          jsonb         NOT NULL,
    iob_model              text          NOT NULL,
    iob_subtraction_policy text          NOT NULL,
    iob_duration_minutes   integer       NOT NULL,
    outcome                text          NOT NULL,
    reason_code            text,
    dose_units             numeric(5, 2),
    breakdown              jsonb,
    warnings               text[]        NOT NULL DEFAULT '{}',
    calculated_at          timestamptz   NOT NULL,
    glucose_reading_id     uuid          REFERENCES glucose_readings (id) ON DELETE CASCADE,
    meal_id                uuid          REFERENCES meals (id) ON DELETE CASCADE,
    device_id              text,
    client_clock_skew_ms   bigint,
    received_at            timestamptz   NOT NULL DEFAULT now(),
    correction_of_id       uuid          REFERENCES dose_calculations (id) ON DELETE CASCADE,

    -- A dose with no engine version is not reproducible, so it is not storable.
    CONSTRAINT ck_dose_calculations_engine_version
        CHECK (length(btrim(engine_version)) > 0),
    CONSTRAINT ck_dose_calculations_engine_inputs_object
        CHECK (jsonb_typeof(engine_inputs) = 'object'),
    -- Every required DoseInput field of the engine must be present.
    CONSTRAINT ck_dose_calculations_engine_inputs_complete CHECK (engine_inputs ?& ARRAY[
        'carbsGrams', 'carbsUserConfirmed', 'currentGlucose', 'glucoseTimestamp',
        'now', 'icr', 'isf', 'targetGlucose', 'activeInsulinEvents', 'penIncrement']),
    CONSTRAINT ck_dose_calculations_breakdown_object
        CHECK (breakdown IS NULL OR jsonb_typeof(breakdown) = 'object'),
    CONSTRAINT ck_dose_calculations_iob_model CHECK (iob_model IN ('bilinear', 'linear')),
    CONSTRAINT ck_dose_calculations_iob_subtraction_policy
        CHECK (iob_subtraction_policy IN ('correction_only')),
    CONSTRAINT ck_dose_calculations_iob_duration_minutes
        CHECK (iob_duration_minutes BETWEEN 180 AND 300),
    CONSTRAINT ck_dose_calculations_outcome CHECK (outcome IN (
        'RECOMMENDATION', 'REQUIRES_HARD_CONFIRMATION', 'LOCKOUT', 'REFUSED')),
    CONSTRAINT ck_dose_calculations_dose_units
        CHECK (dose_units IS NULL OR dose_units BETWEEN 0 AND 100),
    -- Only codes the engine can actually emit.
    CONSTRAINT ck_dose_calculations_warnings
        CHECK (warnings <@ ARRAY['BELOW_TARGET_WITH_IOB']),
    -- The shape of each outcome variant, mirroring the engine's discriminated union:
    -- LOCKOUT and REFUSED carry no dose and no breakdown, by construction.
    CONSTRAINT ck_dose_calculations_outcome_shape CHECK (
        (outcome = 'RECOMMENDATION'
            AND dose_units IS NOT NULL AND breakdown IS NOT NULL AND reason_code IS NULL)
     OR (outcome = 'REQUIRES_HARD_CONFIRMATION'
            AND dose_units IS NOT NULL AND breakdown IS NOT NULL AND reason_code IS NOT NULL)
     OR (outcome IN ('LOCKOUT', 'REFUSED')
            AND dose_units IS NULL AND breakdown IS NULL AND reason_code IS NOT NULL)
    ),
    CONSTRAINT ck_dose_calculations_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_dose_calculations_user_id_calculated_at
    ON dose_calculations (user_id, calculated_at DESC);
CREATE INDEX ix_dose_calculations_user_id_received_at
    ON dose_calculations (user_id, received_at);
CREATE INDEX ix_dose_calculations_parameter_set_id
    ON dose_calculations (parameter_set_id);
CREATE INDEX ix_dose_calculations_glucose_reading_id
    ON dose_calculations (glucose_reading_id) WHERE glucose_reading_id IS NOT NULL;
CREATE INDEX ix_dose_calculations_meal_id
    ON dose_calculations (meal_id) WHERE meal_id IS NOT NULL;
CREATE INDEX ix_dose_calculations_correction_of_id
    ON dose_calculations (correction_of_id) WHERE correction_of_id IS NOT NULL;

-- What was actually injected, which may differ from what was suggested: the user dials the
-- pen. dose_calculation_id is nullable because a user can inject without asking first.
CREATE TABLE injections (
    id                   uuid          PRIMARY KEY,
    user_id              uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    dose_calculation_id  uuid          REFERENCES dose_calculations (id) ON DELETE CASCADE,
    units                numeric(5, 2) NOT NULL,
    insulin_type         text          NOT NULL,
    pen_device_id        text,
    body_site            text          NOT NULL,
    body_map_x           numeric(5, 4),
    body_map_y           numeric(5, 4),
    injected_at          timestamptz   NOT NULL,
    notes                text,
    device_id            text,
    client_clock_skew_ms bigint,
    received_at          timestamptz   NOT NULL DEFAULT now(),
    correction_of_id     uuid          REFERENCES injections (id) ON DELETE CASCADE,

    CONSTRAINT ck_injections_units CHECK (units > 0 AND units <= 100),
    CONSTRAINT ck_injections_insulin_type CHECK (insulin_type IN (
        'rapid_aspart', 'rapid_lispro', 'rapid_glulisine', 'regular_human', 'other')),
    CONSTRAINT ck_injections_body_site CHECK (body_site IN (
        'abdomen_left', 'abdomen_right', 'thigh_left', 'thigh_right',
        'upper_arm_left', 'upper_arm_right', 'buttock_left', 'buttock_right')),
    CONSTRAINT ck_injections_body_map_x CHECK (body_map_x IS NULL OR body_map_x BETWEEN 0 AND 1),
    CONSTRAINT ck_injections_body_map_y CHECK (body_map_y IS NULL OR body_map_y BETWEEN 0 AND 1),
    CONSTRAINT ck_injections_body_map_complete
        CHECK ((body_map_x IS NULL) = (body_map_y IS NULL)),
    CONSTRAINT ck_injections_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_injections_user_id_injected_at ON injections (user_id, injected_at DESC);
CREATE INDEX ix_injections_user_id_received_at ON injections (user_id, received_at);
CREATE INDEX ix_injections_dose_calculation_id
    ON injections (dose_calculation_id) WHERE dose_calculation_id IS NOT NULL;
CREATE INDEX ix_injections_correction_of_id
    ON injections (correction_of_id) WHERE correction_of_id IS NOT NULL;
"""


# --------------------------------------------------------------------------------------
# Prompts and audit
# --------------------------------------------------------------------------------------

META = """
-- The 3% rule: a weight change of 3% or more from the baseline prompts the user to review
-- their therapy parameters. Both weights are copied onto the row so change_pct is a
-- generated column and the prompt stays reproducible if a measurement is later corrected.
--
-- Unlike the clinical event tables this one is MUTABLE: the response arrives later. Changes
-- are recorded in audit_log.
CREATE TABLE weight_change_prompts (
    id                         uuid          PRIMARY KEY,
    user_id                    uuid          NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    triggered_at               timestamptz   NOT NULL,
    baseline_measurement_id    uuid          NOT NULL
        REFERENCES weight_measurements (id) ON DELETE CASCADE,
    current_measurement_id     uuid          NOT NULL
        REFERENCES weight_measurements (id) ON DELETE CASCADE,
    baseline_weight_kg         numeric(5, 2) NOT NULL,
    current_weight_kg          numeric(5, 2) NOT NULL,
    change_pct                 numeric(8, 4)
        GENERATED ALWAYS AS (
            ((current_weight_kg - baseline_weight_kg) / baseline_weight_kg) * 100
        ) STORED,
    response                   text          NOT NULL DEFAULT 'pending',
    responded_at               timestamptz,
    resulting_parameter_set_id uuid          REFERENCES parameter_sets (id) ON DELETE CASCADE,
    created_at                 timestamptz   NOT NULL DEFAULT now(),
    updated_at                 timestamptz   NOT NULL DEFAULT now(),

    CONSTRAINT ck_weight_change_prompts_baseline_weight_kg CHECK (baseline_weight_kg > 0),
    CONSTRAINT ck_weight_change_prompts_current_weight_kg CHECK (current_weight_kg > 0),
    CONSTRAINT ck_weight_change_prompts_distinct_measurements
        CHECK (baseline_measurement_id <> current_measurement_id),
    -- The trigger condition itself: below 3% there is nothing to prompt about.
    CONSTRAINT ck_weight_change_prompts_three_percent_rule CHECK (
        abs(((current_weight_kg - baseline_weight_kg) / baseline_weight_kg) * 100) >= 3),
    CONSTRAINT ck_weight_change_prompts_response CHECK (response IN (
        'pending', 'acknowledged', 'dismissed', 'parameters_updated')),
    CONSTRAINT ck_weight_change_prompts_responded_at
        CHECK ((response = 'pending') = (responded_at IS NULL)),
    CONSTRAINT ck_weight_change_prompts_resulting_parameter_set
        CHECK ((response = 'parameters_updated') = (resulting_parameter_set_id IS NOT NULL))
);

CREATE INDEX ix_weight_change_prompts_user_id_triggered_at
    ON weight_change_prompts (user_id, triggered_at DESC);
CREATE INDEX ix_weight_change_prompts_response
    ON weight_change_prompts (user_id) WHERE response = 'pending';

CREATE TRIGGER trg_weight_change_prompts_updated_at
    BEFORE UPDATE ON weight_change_prompts
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Append-only. actor_user_id goes NULL on erasure while actor_pseudonym survives, so the
-- record that something happened outlives the identity of who did it (GDPR Art. 30 vs 17).
CREATE TABLE audit_log (
    id              bigserial   PRIMARY KEY,
    occurred_at     timestamptz NOT NULL DEFAULT now(),
    actor_type      text        NOT NULL,
    actor_user_id   uuid        REFERENCES users (id) ON DELETE SET NULL,
    actor_pseudonym text,
    action          text        NOT NULL,
    table_name      text        NOT NULL,
    row_id          uuid,
    before          jsonb,
    after           jsonb,
    request_id      text,

    CONSTRAINT ck_audit_log_actor_type
        CHECK (actor_type IN ('user', 'clinician', 'system', 'admin')),
    CONSTRAINT ck_audit_log_action CHECK (length(btrim(action)) > 0),
    CONSTRAINT ck_audit_log_table_name CHECK (length(btrim(table_name)) > 0)
);

CREATE INDEX ix_audit_log_occurred_at ON audit_log (occurred_at DESC);
CREATE INDEX ix_audit_log_table_name_row_id ON audit_log (table_name, row_id);
CREATE INDEX ix_audit_log_actor_user_id
    ON audit_log (actor_user_id) WHERE actor_user_id IS NOT NULL;
"""


APPEND_ONLY_TABLES = (
    "weight_measurements",
    "parameter_sets",
    "parameter_segments",
    "glucose_readings",
    "meals",
    "dose_calculations",
    "injections",
    "audit_log",
)

DROP_ALL = """
DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS weight_change_prompts;
DROP TABLE IF EXISTS injections;
DROP TABLE IF EXISTS dose_calculations;
DROP TABLE IF EXISTS meals;
DROP TABLE IF EXISTS glucose_readings;
DROP TABLE IF EXISTS parameter_segments;
DROP TABLE IF EXISTS parameter_sets;
DROP TABLE IF EXISTS weight_measurements;
DROP TABLE IF EXISTS profiles;
DROP TABLE IF EXISTS users;
DROP FUNCTION IF EXISTS set_updated_at();
DROP FUNCTION IF EXISTS check_parameter_set_coverage();
DROP FUNCTION IF EXISTS forbid_update_delete();
"""


def _run(sql: str) -> None:
    """Send DDL straight to the driver, bypassing SQLAlchemy's ':name' bind parsing.

    In --sql (offline) mode there is no driver, so fall back to op.execute, which emits the
    statement instead of running it. That makes `alembic upgrade head --sql` produce a
    reviewable script.
    """
    if op.get_context().as_sql:
        op.execute(sa.text(sql))
        return
    # Go through the raw DBAPI cursor with NO parameter sequence. psycopg treats '%' as a
    # placeholder the moment any params are passed (exec_driver_sql passes an empty tuple),
    # and the plpgsql RAISE format strings here legitimately contain '%'. With no params,
    # placeholder parsing is off and the DDL reaches the server verbatim.
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    _run(FUNCTIONS)
    _run(IDENTITY)
    _run(PARAMETERS)
    _run(EVENTS)
    _run(META)
    for table in APPEND_ONLY_TABLES:
        _run(
            f"CREATE TRIGGER trg_{table}_append_only "
            f"BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION forbid_update_delete();"
        )


def downgrade() -> None:
    _run(DROP_ALL)
