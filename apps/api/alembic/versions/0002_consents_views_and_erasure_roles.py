"""Consents, current_* views, and a privileged erasure role.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-02

Closes three gaps left by 0001:
  1. no record of what the user was shown and agreed to (consents)
  2. nothing stopping application code from reading superseded rows (current_* views)
  3. the erasure escape hatch could be set by any role, including the app's

PROTOTYPE - synthetic data only. Not validated for real clinical use.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


# --------------------------------------------------------------------------------------
# 1. consents
# --------------------------------------------------------------------------------------

CONSENTS = """
-- What the user was shown, and what they answered. Append-only like every other event
-- table.
--
-- DELIBERATELY LEGALLY NEUTRAL. This table does NOT assert that consent is the lawful basis
-- for anything: there is no legal_basis column, no "consent required" flag, and nothing
-- else in the schema requires a granted row to exist before data may be written. If a
-- lawyer concludes the basis for health_data_processing is contract or vital interests,
-- these rows become evidence of a UX interaction and no schema change is needed.
-- See docs/adr/0005 and docs/data-protection.md.
--
-- TWO MECHANISMS, easily confused:
--   granted = false     -> a NEW DECISION. Withdrawal. Never an UPDATE of the grant.
--   correction_of_id    -> fixing a MIS-RECORDED row (wrong purpose, wrong text version).
CREATE TABLE consents (
    id                   uuid        PRIMARY KEY,
    user_id              uuid        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose              text        NOT NULL,
    consent_text_version text        NOT NULL,
    consent_text_locale  text        NOT NULL DEFAULT 'fr-MA',
    granted              boolean     NOT NULL,
    decided_at           timestamptz NOT NULL,
    device_id            text,
    client_clock_skew_ms bigint,
    received_at          timestamptz NOT NULL DEFAULT now(),
    correction_of_id     uuid        REFERENCES consents (id) ON DELETE CASCADE,

    -- One row per distinct PROCESSING PURPOSE, because a purpose is the unit at which
    -- consent can be given or withdrawn independently.
    CONSTRAINT ck_consents_purpose CHECK (purpose IN (
        'health_data_processing',    -- storing glucose, doses, injections, meals
        'meal_photo_storage',        -- keeping the image, separable from the carb number
        'carb_model_training',       -- using confirmed meals/photos to train the CV model
        'analytics',                 -- product usage analytics
        'clinician_sharing',         -- sharing records with a named clinician
        'research',                  -- aggregated / anonymised research use
        'marketing_communications'   -- email / push marketing
    )),
    -- A consent whose wording is unknown cannot be evidence of anything.
    CONSTRAINT ck_consents_text_version CHECK (length(btrim(consent_text_version)) > 0),
    CONSTRAINT ck_consents_text_locale
        CHECK (consent_text_locale IN ('fr-MA', 'ar-MA', 'en')),
    CONSTRAINT ck_consents_not_self_correction
        CHECK (correction_of_id IS NULL OR correction_of_id <> id)
);

CREATE INDEX ix_consents_user_id_purpose_decided_at
    ON consents (user_id, purpose, decided_at DESC);
CREATE INDEX ix_consents_user_id_received_at ON consents (user_id, received_at);
CREATE INDEX ix_consents_correction_of_id
    ON consents (correction_of_id) WHERE correction_of_id IS NOT NULL;

CREATE TRIGGER trg_consents_append_only
    BEFORE UPDATE OR DELETE ON consents
    FOR EACH ROW EXECUTE FUNCTION forbid_update_delete();
"""


# --------------------------------------------------------------------------------------
# 2. current_* views
# --------------------------------------------------------------------------------------

#: Tables getting the plain "not corrected" view. `consents` is correctable too but needs the
#: extra latest-per-purpose reduction, so it gets CURRENT_CONSENTS below instead.
CORRECTABLE_TABLES = (
    "weight_measurements",
    "glucose_readings",
    "meals",
    "dose_calculations",
    "injections",
)


def _current_view(table: str) -> str:
    """A row is current unless some other row names it as the one it corrects.

    Handles chains for free: with A corrected by B and B corrected by C, only C survives.

    NOTE: `SELECT t.*` is expanded at CREATE time, so adding a column to the base table
    later requires recreating the view in that migration.
    """
    return f"""
CREATE VIEW current_{table} AS
SELECT t.*
  FROM {table} t
 WHERE NOT EXISTS (
     SELECT 1 FROM {table} c WHERE c.correction_of_id = t.id
 );

COMMENT ON VIEW current_{table} IS
    'Rows of {table} not superseded by a correction. Application reads MUST use this view, '
    'never the base table - see apps/api/README.md.';
"""


# current_consents does the same, then reduces to the latest decision per (user, purpose).
#
# Ordering by the DEVICE clock first (decided_at) is a judgment call: a phone offline for a
# day can upload a grant and a withdrawal in either order, so received_at would give the
# wrong answer - but decided_at trusts a clock the system knows it cannot verify
# (dosing-engine SR-16). Flagged as an open question in docs/data-protection.md.
#
# `granted ASC` is the final tiebreaker so that on an exact tie WITHDRAWAL WINS: fail closed.
CURRENT_CONSENTS = """
CREATE VIEW current_consents AS
SELECT DISTINCT ON (c.user_id, c.purpose) c.*
  FROM consents c
 WHERE NOT EXISTS (
     SELECT 1 FROM consents s WHERE s.correction_of_id = c.id
 )
 ORDER BY c.user_id, c.purpose, c.decided_at DESC, c.received_at DESC, c.granted ASC;

COMMENT ON VIEW current_consents IS
    'Latest consent decision per (user_id, purpose), excluding corrected rows. On an exact '
    'timestamp tie, withdrawal wins (fail closed).';
"""


# --------------------------------------------------------------------------------------
# 3. Erasure hardening
# --------------------------------------------------------------------------------------

# Roles are cluster-wide, so create them only if absent and leave them alone on downgrade:
# another database in the same cluster may be using them.
ROLES = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'insuliscan_app') THEN
        CREATE ROLE insuliscan_app NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'insuliscan_erasure') THEN
        CREATE ROLE insuliscan_erasure NOLOGIN;
    END IF;
END
$$;
"""

GRANTS = """
GRANT USAGE ON SCHEMA public TO insuliscan_app, insuliscan_erasure;

-- The application reads and appends. It never updates or deletes clinical history.
GRANT SELECT, INSERT ON
    users, profiles, weight_measurements, parameter_sets, parameter_segments,
    glucose_readings, meals, dose_calculations, injections, weight_change_prompts,
    consents, audit_log
TO insuliscan_app;

-- The three mutable tables.
GRANT UPDATE ON users, profiles, weight_change_prompts TO insuliscan_app;

GRANT SELECT ON
    current_weight_measurements, current_glucose_readings, current_meals,
    current_dose_calculations, current_injections, current_consents
TO insuliscan_app;

GRANT USAGE, SELECT ON SEQUENCE audit_log_id_seq TO insuliscan_app;

-- The erasure role needs DELETE on users only: a referential action (ON DELETE CASCADE) is
-- performed as a system operation and does not check privileges on the referencing tables.
-- It also needs to write its own audit row, because log_user_erasure() is SECURITY INVOKER.
GRANT SELECT, DELETE ON users TO insuliscan_erasure;
GRANT SELECT, INSERT ON audit_log TO insuliscan_erasure;
GRANT USAGE, SELECT ON SEQUENCE audit_log_id_seq TO insuliscan_erasure;

-- NOTE what is deliberately absent: insuliscan_app is NOT granted insuliscan_erasure, and
-- neither role is granted to the other WITH ADMIN OPTION, so the app role cannot SET ROLE
-- into the erasure role nor grant it to itself.
"""

# The GUC alone is no longer enough: the current role must also be a member of
# insuliscan_erasure. A superuser passes pg_has_role for every role, which is why the tests
# that prove "the normal role cannot erase" connect as real non-superuser login roles.
FORBID_UPDATE_DELETE_V2 = """
CREATE OR REPLACE FUNCTION forbid_update_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('insuliscan.allow_erasure', true) = 'on' THEN
        IF NOT pg_has_role(current_user, 'insuliscan_erasure', 'member') THEN
            RAISE EXCEPTION
                'role % may not set insuliscan.allow_erasure: membership of '
                'insuliscan_erasure is required', current_user
                USING ERRCODE = 'insufficient_privilege';
        END IF;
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
"""

# Enforced by the database rather than left to whatever script performs the erasure.
#
# SECURITY INVOKER (the default), NOT SECURITY DEFINER: inside a DEFINER function
# current_user is the function owner, which would both defeat the membership check and log
# the wrong role.
#
# before/after are left NULL ON PURPOSE. Writing the erased person's data into audit_log
# would defeat the erasure it is recording.
ERASURE_AUDIT = """
CREATE FUNCTION log_user_erasure() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- IS DISTINCT FROM, not <>. An unset GUC returns NULL, and `NULL <> 'on'` is NULL, not
    -- TRUE - so with plain <> this whole condition evaluates to NULL for a role that IS a
    -- member, the IF is not taken, and the gate silently opens with no flag set.
    IF current_setting('insuliscan.allow_erasure', true) IS DISTINCT FROM 'on'
       OR NOT pg_has_role(current_user, 'insuliscan_erasure', 'member') THEN
        RAISE EXCEPTION
            'erasing a user requires SET LOCAL insuliscan.allow_erasure and membership of '
            'insuliscan_erasure (role % has it not)', current_user
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    INSERT INTO audit_log (actor_type, actor_user_id, actor_pseudonym, action,
                           table_name, row_id, before, after)
    VALUES ('system', NULL, current_user, 'erase_user', 'users', OLD.id, NULL, NULL);

    RETURN OLD;
END;
$$;

-- users carries no append-only trigger, so without this a childless user could be deleted
-- by anyone. Now every user deletion is gated AND audited.
CREATE TRIGGER trg_users_erasure_audit
    BEFORE DELETE ON users
    FOR EACH ROW EXECUTE FUNCTION log_user_erasure();
"""


# --------------------------------------------------------------------------------------

DOWNGRADE = """
DROP TRIGGER IF EXISTS trg_users_erasure_audit ON users;
DROP FUNCTION IF EXISTS log_user_erasure();

CREATE OR REPLACE FUNCTION forbid_update_delete() RETURNS trigger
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

DROP VIEW IF EXISTS current_consents;
DROP VIEW IF EXISTS current_injections;
DROP VIEW IF EXISTS current_dose_calculations;
DROP VIEW IF EXISTS current_meals;
DROP VIEW IF EXISTS current_glucose_readings;
DROP VIEW IF EXISTS current_weight_measurements;

DROP TABLE IF EXISTS consents;

-- The roles are intentionally NOT dropped: they are cluster-wide and another database may
-- be using them. Drop them by hand if this cluster is only ever InsuliScan.
"""


def _run(sql: str) -> None:
    """Send DDL straight to the driver via a parameter-less cursor.

    psycopg treats '%' as a placeholder as soon as any parameter sequence is passed, and the
    plpgsql RAISE format strings here legitimately contain '%'. In --sql (offline) mode there
    is no driver, so emit the statement instead.
    """
    if op.get_context().as_sql:
        op.execute(sa.text(sql))
        return
    with op.get_bind().connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    _run(CONSENTS)
    for table in CORRECTABLE_TABLES:
        _run(_current_view(table))
    _run(CURRENT_CONSENTS)
    _run(ROLES)
    _run(GRANTS)
    _run(FORBID_UPDATE_DELETE_V2)
    _run(ERASURE_AUDIT)


def downgrade() -> None:
    _run(DOWNGRADE)
