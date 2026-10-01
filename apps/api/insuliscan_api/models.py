"""SQLAlchemy models for the InsuliScan schema.

PROTOTYPE - synthetic data only. See docs/data-protection.md.

SCOPE OF THIS FILE: tables, columns, types, nullability, keys and indexes - everything the
ORM and the drift test need. **CHECK constraints, the exclusion constraint and the triggers
live in `alembic/versions/0001_initial_schema.py` and are the database's business, not the
ORM's.** Duplicating ~40 CHECK expressions here would add a second place to get them wrong
with nothing reading them; `tests/test_constraints.py` proves the database enforces them.

Read the migration for the rules. Read this for the shape.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INT4RANGE, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from insuliscan_api.db import Base

Timestamptz = DateTime(timezone=True)

NOW = text("now()")


def _uuid_pk() -> Mapped[uuid.UUID]:
    """Client-generated primary key: offline inserts need no server round-trip, and a
    replayed sync is idempotent. Deliberately has NO server default, so a client that
    forgets to supply one fails loudly instead of losing replay protection."""
    return mapped_column(UUID(as_uuid=True), primary_key=True)


def _user_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )


# --------------------------------------------------------------------------------------
# Identity
# --------------------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    auth_subject: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    locale: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'fr-MA'"))
    preferred_glucose_unit: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'mg_dl'")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    #: When the user asked to be erased. The erasure job deletes the row afterwards.
    erasure_requested_at: Mapped[dt.datetime | None] = mapped_column(Timestamptz)

    __table_args__ = (
        UniqueConstraint("auth_subject", name="uq_users_auth_subject"),
        UniqueConstraint("email", name="uq_users_email"),
    )


class Profile(Base):
    """One row per user. Mutable, unlike the clinical tables; changes go to audit_log."""

    __tablename__ = "profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    sex: Mapped[str] = mapped_column(Text, nullable=False)
    birth_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    height_cm: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    diabetes_type: Mapped[str | None] = mapped_column(Text)
    diagnosed_on: Mapped[dt.date | None] = mapped_column(Date)
    created_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )


class WeightMeasurement(Base):
    """Append-only. Feeds the 3% weight-change rule."""

    __tablename__ = "weight_measurements"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    measured_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("weight_measurements.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index("ix_weight_measurements_user_id_measured_at", "user_id", text("measured_at DESC")),
        Index("ix_weight_measurements_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_weight_measurements_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


# --------------------------------------------------------------------------------------
# Versioned therapy parameters
# --------------------------------------------------------------------------------------


class ParameterSet(Base):
    """Immutable, versioned therapy settings.

    No `effective_until`: closing a superseded row would be an UPDATE. The set in force at
    time T is the greatest `effective_from <= T`. See ADR 0004.

    Pen increment, insulin type and the IOB settings live here rather than on the profile
    because they are dosing inputs: a past dose must be traceable to all of them.
    """

    __tablename__ = "parameter_sets"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    insulin_type: Mapped[str] = mapped_column(Text, nullable=False)
    pen_increment: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    iob_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    iob_model: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'bilinear'")
    )
    iob_subtraction_policy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'correction_only'")
    )
    hypo_threshold_mgdl: Mapped[Decimal] = mapped_column(
        Numeric(5, 1), nullable=False, server_default=text("70")
    )
    soft_cap_units: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default=text("15")
    )
    max_activity_reduction_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("50")
    )
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    change_reason: Mapped[str | None] = mapped_column(Text)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parameter_sets.id", ondelete="CASCADE")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )

    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_parameter_sets_user_id_version"),
        UniqueConstraint(
            "user_id", "effective_from", name="uq_parameter_sets_user_id_effective_from"
        ),
        Index(
            "ix_parameter_sets_user_id_effective_from", "user_id", text("effective_from DESC")
        ),
    )


class ParameterSegment(Base):
    """One time-of-day band of a schedule, as minutes from local midnight in [0, 1440).

    A 22:00-06:00 band is TWO rows: [1320,1440) and [0,360). Overlaps are blocked by an
    exclusion constraint and full 24 h coverage by a deferred constraint trigger - both in
    the migration.
    """

    __tablename__ = "parameter_segments"

    id: Mapped[uuid.UUID] = _uuid_pk()
    parameter_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("parameter_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    day_minutes: Mapped[object] = mapped_column(INT4RANGE, nullable=False)
    icr: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    isf: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    target_glucose_mgdl: Mapped[Decimal] = mapped_column(Numeric(5, 1), nullable=False)

    __table_args__ = (Index("ix_parameter_segments_parameter_set_id", "parameter_set_id"),)


# --------------------------------------------------------------------------------------
# Clinical events (append-only)
# --------------------------------------------------------------------------------------


class GlucoseReading(Base):
    """Append-only.

    `measured_at` is the DEVICE clock, `received_at` the server's. They are never conflated:
    the engine cannot detect a wrong device clock (dosing-engine SR-16), so both are kept
    along with the client's own skew estimate.

    `value_mgdl` is canonical; `entered_value` + `entered_unit` preserve what the user
    actually typed, so a unit-conversion bug stays detectable afterwards.
    """

    __tablename__ = "glucose_readings"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    value_mgdl: Mapped[Decimal] = mapped_column(Numeric(5, 1), nullable=False)
    entered_value: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    entered_unit: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    trend_mgdl_per_min: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    trend_arrow: Mapped[str | None] = mapped_column(Text)
    sensor_serial: Mapped[str | None] = mapped_column(Text)
    measured_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("glucose_readings.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index("ix_glucose_readings_user_id_measured_at", "user_id", text("measured_at DESC")),
        Index("ix_glucose_readings_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_glucose_readings_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


class Meal(Base):
    """Append-only, written ONCE at confirmation (drafts stay on the device).

    The CV estimate and the human-confirmed value are separate columns and both are kept:
    the engine refuses to dose on unconfirmed carbs, and the pair is the evidence of who
    decided what. `manual_override` is derived by the database, not asserted by the client.
    """

    __tablename__ = "meals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    eaten_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    photo_bucket: Mapped[str | None] = mapped_column(Text)
    photo_object_key: Mapped[str | None] = mapped_column(Text)
    photo_sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    cv_estimated_carbs_g: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    cv_model_version: Mapped[str | None] = mapped_column(Text)
    cv_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    confirmed_carbs_g: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    confirmed_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    manual_override: Mapped[bool] = mapped_column(
        Boolean,
        Computed("confirmed_carbs_g IS DISTINCT FROM cv_estimated_carbs_g", persisted=True),
        nullable=False,
    )
    protein_g: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    fat_g: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    fiber_g: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    calories_kcal: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meals.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index("ix_meals_user_id_eaten_at", "user_id", text("eaten_at DESC")),
        Index("ix_meals_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_meals_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


class DoseCalculation(Base):
    """Append-only. The reproducibility record.

    Stores everything needed to re-run the on-device engine years later and get the same
    answer: the exact `engine_inputs`, the `engine_version`, the IOB model and subtraction
    policy in force, the `breakdown` and `warnings` returned, and the outcome variant.

    The server stores this; it never produces it (ADR 0002).
    """

    __tablename__ = "dose_calculations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    parameter_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("parameter_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    engine_version: Mapped[str] = mapped_column(Text, nullable=False)
    engine_inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    iob_model: Mapped[str] = mapped_column(Text, nullable=False)
    iob_subtraction_policy: Mapped[str] = mapped_column(Text, nullable=False)
    iob_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(Text)
    dose_units: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    breakdown: Mapped[dict | None] = mapped_column(JSONB)
    warnings: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    #: The engine's `now` argument - the device clock at calculation time.
    calculated_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    glucose_reading_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("glucose_readings.id", ondelete="CASCADE")
    )
    meal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meals.id", ondelete="CASCADE")
    )
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dose_calculations.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index(
            "ix_dose_calculations_user_id_calculated_at", "user_id", text("calculated_at DESC")
        ),
        Index("ix_dose_calculations_user_id_received_at", "user_id", "received_at"),
        Index("ix_dose_calculations_parameter_set_id", "parameter_set_id"),
        Index(
            "ix_dose_calculations_glucose_reading_id",
            "glucose_reading_id",
            postgresql_where=text("glucose_reading_id IS NOT NULL"),
        ),
        Index(
            "ix_dose_calculations_meal_id",
            "meal_id",
            postgresql_where=text("meal_id IS NOT NULL"),
        ),
        Index(
            "ix_dose_calculations_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


class Injection(Base):
    """Append-only. What was actually injected, which may differ from what was suggested -
    the user dials the pen. `dose_calculation_id` is nullable: injecting without asking the
    app first is a legitimate flow."""

    __tablename__ = "injections"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    dose_calculation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dose_calculations.id", ondelete="CASCADE")
    )
    units: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    insulin_type: Mapped[str] = mapped_column(Text, nullable=False)
    pen_device_id: Mapped[str | None] = mapped_column(Text)
    body_site: Mapped[str] = mapped_column(Text, nullable=False)
    body_map_x: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    body_map_y: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    injected_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("injections.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index("ix_injections_user_id_injected_at", "user_id", text("injected_at DESC")),
        Index("ix_injections_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_injections_dose_calculation_id",
            "dose_calculation_id",
            postgresql_where=text("dose_calculation_id IS NOT NULL"),
        ),
        Index(
            "ix_injections_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


# --------------------------------------------------------------------------------------
# Prompts and audit
# --------------------------------------------------------------------------------------


class WeightChangePrompt(Base):
    """The 3% rule: a weight change of >= 3% from baseline prompts a parameter review.

    MUTABLE, unlike the clinical tables - the response arrives later. Both weights are
    copied onto the row so `change_pct` can be a generated column and the prompt stays
    reproducible even if a measurement is later corrected.
    """

    __tablename__ = "weight_change_prompts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    triggered_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    baseline_measurement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("weight_measurements.id", ondelete="CASCADE"),
        nullable=False,
    )
    current_measurement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("weight_measurements.id", ondelete="CASCADE"),
        nullable=False,
    )
    baseline_weight_kg: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    current_weight_kg: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    change_pct: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 4),
        Computed(
            "((current_weight_kg - baseline_weight_kg) / baseline_weight_kg) * 100",
            persisted=True,
        ),
    )
    response: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    responded_at: Mapped[dt.datetime | None] = mapped_column(Timestamptz)
    resulting_parameter_set_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("parameter_sets.id", ondelete="CASCADE")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )

    __table_args__ = (
        Index(
            "ix_weight_change_prompts_user_id_triggered_at", "user_id", text("triggered_at DESC")
        ),
        Index(
            "ix_weight_change_prompts_response",
            "user_id",
            postgresql_where=text("response = 'pending'"),
        ),
    )


class Consent(Base):
    """Append-only record of what the user was shown and what they answered.

    DELIBERATELY LEGALLY NEUTRAL: there is no `legal_basis` column and nothing else in the
    schema requires a granted row before data may be written. Whether consent is the lawful
    basis for any given purpose is a question for a lawyer, not for this table. See ADR 0005
    and docs/data-protection.md.

    Two mechanisms that are easy to confuse:
      * `granted = False` is a NEW DECISION - a withdrawal. Never an update of the grant.
      * `correction_of_id` fixes a MIS-RECORDED row.

    Read through the `current_consents` view, which reduces to the latest decision per
    (user_id, purpose) and excludes corrected rows.
    """

    __tablename__ = "consents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _user_fk()
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    consent_text_version: Mapped[str] = mapped_column(Text, nullable=False)
    consent_text_locale: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'fr-MA'")
    )
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    decided_at: Mapped[dt.datetime] = mapped_column(Timestamptz, nullable=False)
    device_id: Mapped[str | None] = mapped_column(Text)
    client_clock_skew_ms: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    correction_of_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("consents.id", ondelete="CASCADE")
    )

    __table_args__ = (
        Index(
            "ix_consents_user_id_purpose_decided_at",
            "user_id",
            "purpose",
            text("decided_at DESC"),
        ),
        Index("ix_consents_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_consents_correction_of_id",
            "correction_of_id",
            postgresql_where=text("correction_of_id IS NOT NULL"),
        ),
    )


#: The consent purposes the database accepts. Mirrors ck_consents_purpose in migration 0002.
CONSENT_PURPOSES = (
    "health_data_processing",
    "meal_photo_storage",
    "carb_model_training",
    "analytics",
    "clinician_sharing",
    "research",
    "marketing_communications",
)


class AuditLogEntry(Base):
    """Append-only. `actor_user_id` goes NULL on erasure while `actor_pseudonym` survives:
    the record that something happened outlives the identity of who did it (GDPR Art. 30
    records-of-processing vs Art. 17 erasure). See docs/data-protection.md."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[dt.datetime] = mapped_column(
        Timestamptz, nullable=False, server_default=NOW
    )
    actor_type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_pseudonym: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    row_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_audit_log_occurred_at", text("occurred_at DESC")),
        Index("ix_audit_log_table_name_row_id", "table_name", "row_id"),
        Index(
            "ix_audit_log_actor_user_id",
            "actor_user_id",
            postgresql_where=text("actor_user_id IS NOT NULL"),
        ),
    )


#: Tables guarded by the append-only trigger. Corrections are new rows with
#: `correction_of_id` set; the only exception is the erasure procedure, which needs BOTH
#: `SET LOCAL insuliscan.allow_erasure = 'on'` AND membership of the `insuliscan_erasure`
#: role (migration 0002).
APPEND_ONLY_TABLES = (
    "weight_measurements",
    "parameter_sets",
    "parameter_segments",
    "glucose_readings",
    "meals",
    "dose_calculations",
    "injections",
    "consents",
    "audit_log",
)

#: Tables that may be updated in place. Changes belong in audit_log.
MUTABLE_TABLES = ("users", "profiles", "weight_change_prompts")

#: base table -> the view application reads MUST go through. A row absent from the view has
#: been superseded by a correction. See apps/api/README.md and ADR 0005.
CURRENT_VIEWS = {
    "weight_measurements": "current_weight_measurements",
    "glucose_readings": "current_glucose_readings",
    "meals": "current_meals",
    "dose_calculations": "current_dose_calculations",
    "injections": "current_injections",
    "consents": "current_consents",
}

#: Cluster-wide roles created by migration 0002. `insuliscan_app` is never granted
#: `insuliscan_erasure`.
APP_ROLE = "insuliscan_app"
ERASURE_ROLE = "insuliscan_erasure"
