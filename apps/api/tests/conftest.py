"""Test fixtures: a throwaway database, migrated with Alembic, plus row factories.

These tests assert that **PostgreSQL** rejects bad data, not that the ORM does. That means a
real server: the schema uses an exclusion constraint, a deferred constraint trigger,
generated columns and int4range. SQLite cannot stand in.

If no server is reachable the suite fails loudly with instructions rather than skipping -
a silently skipped constraint test is worse than no test.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

API_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_ADMIN_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
TEST_DB_NAME = "insuliscan_test"

#: Fixed instant for every test, so nothing depends on the wall clock.
T0 = dt.datetime(2026, 10, 1, 12, 0, tzinfo=dt.timezone.utc)

#: Non-superuser login roles, created per session. They exist because a SUPERUSER passes
#: pg_has_role() for every role, so the erasure tests cannot prove anything on the `postgres`
#: connection.
APP_LOGIN = "insuliscan_app_test"
ERASURE_LOGIN = "insuliscan_eraser_test"
#: Has DELETE on users but NOT membership of insuliscan_erasure, so it gets past the
#: privilege check and is stopped by the trigger. Without it the trigger's membership
#: test would be untested: the plain app role is blocked earlier, by its grants.
PRIVILEGED_LOGIN = "insuliscan_privileged_test"
LOGIN_PASSWORD = "synthetic-test-only"

ALL_TABLES = (
    "audit_log",
    "consents",
    "weight_change_prompts",
    "injections",
    "dose_calculations",
    "meals",
    "glucose_readings",
    "parameter_segments",
    "parameter_sets",
    "weight_measurements",
    "profiles",
    "users",
)

#: A minimal, complete set of engine inputs - every key the engine's DoseInput requires.
ENGINE_INPUTS = {
    "carbsGrams": 60,
    "carbsUserConfirmed": True,
    "currentGlucose": 180,
    "glucoseTimestamp": 1767268800000,
    "now": 1767269100000,
    "icr": 10,
    "isf": 50,
    "targetGlucose": 110,
    "activeInsulinEvents": [],
    "penIncrement": 0.5,
}


def _admin_url() -> str:
    """Maintenance connection, used only to create/drop the test database."""
    return os.environ.get("ADMIN_DATABASE_URL", DEFAULT_ADMIN_URL)


def _test_url() -> str:
    """The database the tests actually run against."""
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    # NB: str(URL) masks the password as "***" - render_as_string(hide_password=False) is
    # the only way to keep a usable credential when rebuilding a URL.
    return make_url(_admin_url()).set(database=TEST_DB_NAME).render_as_string(hide_password=False)


def _create_test_database(test_url: str) -> None:
    admin = create_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    name = make_url(test_url).database
    try:
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": name},
            )
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    except OperationalError as exc:
        raise pytest.UsageError(
            "Cannot reach PostgreSQL to create the test database.\n"
            f"  tried: {make_url(_admin_url()).render_as_string(hide_password=True)}\n"
            f"  error: {exc.orig}\n\n"
            "Install a local server (winget install -e --id PostgreSQL.PostgreSQL.17) or "
            "set ADMIN_DATABASE_URL / DATABASE_URL to point at one. These tests need a real "
            "PostgreSQL: the schema relies on an exclusion constraint, a deferred constraint "
            "trigger, generated columns and int4range."
        ) from exc
    finally:
        admin.dispose()


def alembic_config(url: str) -> Config:
    config = Config(str(API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(API_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    url = _test_url()
    if not os.environ.get("DATABASE_URL"):
        _create_test_database(url)
    return url


@pytest.fixture(scope="session")
def migrated_engine(database_url: str) -> Iterator[Engine]:
    """A migrated database. `alembic upgrade head` runs exactly once per session."""
    command.upgrade(alembic_config(database_url), "head")
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def login_roles(migrated_engine: Engine, database_url: str) -> dict[str, str]:
    """Create two NON-SUPERUSER login roles and return their connection URLs.

    `APP_LOGIN` is a member of insuliscan_app only. `ERASURE_LOGIN` is additionally a member
    of insuliscan_erasure. The distinction is the whole point of the erasure tests, and it is
    invisible on a superuser connection because a superuser passes pg_has_role() for every
    role.
    """
    with migrated_engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")
        for login, groups in (
            (APP_LOGIN, ["insuliscan_app"]),
            (ERASURE_LOGIN, ["insuliscan_app", "insuliscan_erasure"]),
            (PRIVILEGED_LOGIN, ["insuliscan_app"]),
        ):
            conn.exec_driver_sql(
                f"""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{login}') THEN
                        CREATE ROLE {login} LOGIN PASSWORD '{LOGIN_PASSWORD}';
                    END IF;
                END
                $$;
                """
            )
            for group in groups:
                conn.exec_driver_sql(f"GRANT {group} TO {login}")
        # Deliberately over-privileged on users, but still not in the erasure role.
        conn.exec_driver_sql(f"GRANT DELETE ON users TO {PRIVILEGED_LOGIN}")
        conn.commit()

    base = make_url(database_url)
    return {
        role: base.set(username=role, password=LOGIN_PASSWORD).render_as_string(
            hide_password=False
        )
        for role in (APP_LOGIN, ERASURE_LOGIN, PRIVILEGED_LOGIN)
    }


@pytest.fixture
def conn(migrated_engine: Engine) -> Iterator[Connection]:
    """A connection whose transaction is always rolled back.

    Immediate constraints (CHECK, FK, UNIQUE, EXCLUDE) fire on INSERT, so they are testable
    here. Deferred constraint triggers are NOT - use `committing_conn` for those.
    """
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


@pytest.fixture
def committing_conn(migrated_engine: Engine) -> Iterator[Connection]:
    """A connection that really commits, for the DEFERRABLE INITIALLY DEFERRED coverage
    trigger, which only fires at COMMIT. Cleaned up with TRUNCATE, which does not fire the
    append-only row triggers."""
    with migrated_engine.connect() as connection:
        try:
            yield connection
        finally:
            connection.rollback()
            connection.exec_driver_sql(
                f"TRUNCATE {', '.join(ALL_TABLES)} RESTART IDENTITY CASCADE"
            )
            connection.commit()


# --------------------------------------------------------------------------------------
# Row factories. Each returns the id it inserted.
# --------------------------------------------------------------------------------------


def insert_user(conn: Connection, **over: object) -> uuid.UUID:
    user_id = over.pop("id", uuid.uuid4())
    suffix = str(user_id)[:8]
    params = {
        "id": user_id,
        "auth_subject": f"auth|{suffix}",
        "email": f"synthetic-{suffix}@example.test",
        **over,
    }
    conn.execute(
        text(
            "INSERT INTO users (id, auth_subject, email) "
            "VALUES (:id, :auth_subject, :email)"
        ),
        params,
    )
    return user_id


def insert_parameter_set(conn: Connection, user_id: uuid.UUID, **over: object) -> uuid.UUID:
    """Insert a parameter set AND a full-day segment, so the coverage trigger is satisfied
    if the caller commits."""
    set_id = over.pop("id", uuid.uuid4())
    with_segment = over.pop("with_segment", True)
    params = {
        "id": set_id,
        "user_id": user_id,
        "version": over.pop("version", 1),
        "effective_from": over.pop("effective_from", T0),
        "insulin_type": over.pop("insulin_type", "rapid_aspart"),
        "pen_increment": over.pop("pen_increment", 0.5),
        "iob_duration_minutes": over.pop("iob_duration_minutes", 240),
        "created_by": over.pop("created_by", "user"),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO parameter_sets ({columns}) VALUES ({placeholders})"), params)
    if with_segment:
        insert_segment(conn, set_id, 0, 1440)
    return set_id


def insert_segment(
    conn: Connection, parameter_set_id: uuid.UUID, low: int, high: int, **over: object
) -> uuid.UUID:
    segment_id = over.pop("id", uuid.uuid4())
    conn.execute(
        text(
            "INSERT INTO parameter_segments "
            "(id, parameter_set_id, day_minutes, icr, isf, target_glucose_mgdl) "
            "VALUES (:id, :parameter_set_id, int4range(:low, :high), :icr, :isf, :target)"
        ),
        {
            "id": segment_id,
            "parameter_set_id": parameter_set_id,
            "low": low,
            "high": high,
            "icr": over.pop("icr", 10),
            "isf": over.pop("isf", 50),
            "target": over.pop("target", 110),
        },
    )
    return segment_id


def insert_glucose_reading(conn: Connection, user_id: uuid.UUID, **over: object) -> uuid.UUID:
    reading_id = over.pop("id", uuid.uuid4())
    params = {
        "id": reading_id,
        "user_id": user_id,
        "value_mgdl": over.pop("value_mgdl", 180),
        "entered_value": over.pop("entered_value", 180),
        "entered_unit": over.pop("entered_unit", "mg_dl"),
        "source": over.pop("source", "manual"),
        "measured_at": over.pop("measured_at", T0),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO glucose_readings ({columns}) VALUES ({placeholders})"), params)
    return reading_id


def insert_meal(conn: Connection, user_id: uuid.UUID, **over: object) -> uuid.UUID:
    meal_id = over.pop("id", uuid.uuid4())
    params = {
        "id": meal_id,
        "user_id": user_id,
        "eaten_at": over.pop("eaten_at", T0),
        "confirmed_carbs_g": over.pop("confirmed_carbs_g", 60),
        "confirmed_at": over.pop("confirmed_at", T0),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO meals ({columns}) VALUES ({placeholders})"), params)
    return meal_id


def insert_dose_calculation(
    conn: Connection, user_id: uuid.UUID, parameter_set_id: uuid.UUID, **over: object
) -> uuid.UUID:
    dose_id = over.pop("id", uuid.uuid4())
    params: dict[str, object] = {
        "id": dose_id,
        "user_id": user_id,
        "parameter_set_id": parameter_set_id,
        "engine_version": over.pop("engine_version", "0.0.0"),
        "iob_model": over.pop("iob_model", "bilinear"),
        "iob_subtraction_policy": over.pop("iob_subtraction_policy", "correction_only"),
        "iob_duration_minutes": over.pop("iob_duration_minutes", 240),
        "outcome": over.pop("outcome", "RECOMMENDATION"),
        "dose_units": over.pop("dose_units", "7.5"),
        "calculated_at": over.pop("calculated_at", T0),
    }
    engine_inputs = over.pop("engine_inputs", ENGINE_INPUTS)
    breakdown = over.pop("breakdown", {"foodBolusUnits": 6, "totalUnits": 7.5})
    params.update(over)

    columns = list(params) + ["engine_inputs", "breakdown"]
    placeholders = [f":{key}" for key in params] + [
        "CAST(:engine_inputs AS jsonb)",
        "CAST(:breakdown AS jsonb)",
    ]
    conn.execute(
        text(
            f"INSERT INTO dose_calculations ({', '.join(columns)}) "
            f"VALUES ({', '.join(placeholders)})"
        ),
        {
            **params,
            "engine_inputs": json.dumps(engine_inputs) if engine_inputs is not None else None,
            "breakdown": json.dumps(breakdown) if breakdown is not None else None,
        },
    )
    return dose_id


def insert_injection(conn: Connection, user_id: uuid.UUID, **over: object) -> uuid.UUID:
    injection_id = over.pop("id", uuid.uuid4())
    params = {
        "id": injection_id,
        "user_id": user_id,
        "units": over.pop("units", "7.5"),
        "insulin_type": over.pop("insulin_type", "rapid_aspart"),
        "body_site": over.pop("body_site", "abdomen_left"),
        "injected_at": over.pop("injected_at", T0),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO injections ({columns}) VALUES ({placeholders})"), params)
    return injection_id


def insert_weight_measurement(
    conn: Connection, user_id: uuid.UUID, weight_kg: object = 80, **over: object
) -> uuid.UUID:
    measurement_id = over.pop("id", uuid.uuid4())
    params = {
        "id": measurement_id,
        "user_id": user_id,
        "weight_kg": weight_kg,
        "measured_at": over.pop("measured_at", T0),
        "source": over.pop("source", "manual"),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(
        text(f"INSERT INTO weight_measurements ({columns}) VALUES ({placeholders})"), params
    )
    return measurement_id


def insert_consent(
    conn: Connection, user_id: uuid.UUID, granted: bool = True, **over: object
) -> uuid.UUID:
    consent_id = over.pop("id", uuid.uuid4())
    params = {
        "id": consent_id,
        "user_id": user_id,
        "purpose": over.pop("purpose", "health_data_processing"),
        "consent_text_version": over.pop("consent_text_version", "2026-10-01-v1"),
        "granted": granted,
        "decided_at": over.pop("decided_at", T0),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO consents ({columns}) VALUES ({placeholders})"), params)
    return consent_id


def insert_audit_entry(conn: Connection, **over: object) -> None:
    params = {
        "actor_type": over.pop("actor_type", "user"),
        "actor_user_id": over.pop("actor_user_id", None),
        "action": over.pop("action", "insert"),
        "table_name": over.pop("table_name", "injections"),
    }
    params.update(over)
    columns = ", ".join(params)
    placeholders = ", ".join(f":{key}" for key in params)
    conn.execute(text(f"INSERT INTO audit_log ({columns}) VALUES ({placeholders})"), params)
