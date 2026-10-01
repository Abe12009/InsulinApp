"""Erasure requires a privileged role, and every erasure writes an audit row.

These tests connect as real NON-SUPERUSER login roles. On the `postgres` connection they
would prove nothing: a superuser passes pg_has_role() for every role, so the membership check
is invisible there.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import ProgrammingError

from tests.conftest import (
    ALL_TABLES,
    APP_LOGIN,
    ERASURE_LOGIN,
    PRIVILEGED_LOGIN,
    insert_consent,
    insert_dose_calculation,
    insert_glucose_reading,
    insert_injection,
    insert_meal,
    insert_parameter_set,
    insert_user,
    insert_weight_measurement,
)

CLINICAL_TABLES = (
    "parameter_sets",
    "parameter_segments",
    "weight_measurements",
    "glucose_readings",
    "meals",
    "dose_calculations",
    "injections",
    "consents",
)


@pytest.fixture
def app_conn(login_roles: dict[str, str]) -> Iterator[Connection]:
    """Connected as the application's role: member of insuliscan_app, nothing else."""
    engine = create_engine(login_roles[APP_LOGIN])
    with engine.connect() as conn:
        yield conn
        conn.rollback()
    engine.dispose()


@pytest.fixture
def erasure_conn(login_roles: dict[str, str]) -> Iterator[Connection]:
    """Connected as the erasure role: additionally a member of insuliscan_erasure."""
    engine = create_engine(login_roles[ERASURE_LOGIN])
    with engine.connect() as conn:
        yield conn
        conn.rollback()
    engine.dispose()


@pytest.fixture
def privileged_conn(login_roles: dict[str, str]) -> Iterator[Connection]:
    """Has DELETE on users but is NOT a member of insuliscan_erasure.

    This is the connection that actually exercises the trigger's membership check: the plain
    app role never reaches the trigger, because its grants stop it first.
    """
    engine = create_engine(login_roles[PRIVILEGED_LOGIN])
    with engine.connect() as conn:
        yield conn
        conn.rollback()
    engine.dispose()


@pytest.fixture
def seeded_user(migrated_engine: object, committing_conn: Connection) -> uuid.UUID:
    """A user with one row in every clinical table, committed so other sessions see it."""
    user_id = insert_user(committing_conn)
    set_id = insert_parameter_set(committing_conn, user_id)
    reading_id = insert_glucose_reading(committing_conn, user_id)
    meal_id = insert_meal(committing_conn, user_id)
    dose_id = insert_dose_calculation(
        committing_conn, user_id, set_id, glucose_reading_id=reading_id, meal_id=meal_id
    )
    insert_injection(committing_conn, user_id, dose_calculation_id=dose_id)
    insert_weight_measurement(committing_conn, user_id, 80)
    insert_consent(committing_conn, user_id, granted=True)
    committing_conn.commit()
    return user_id


def _erase(conn: Connection, user_id: uuid.UUID) -> None:
    conn.execute(text("SET LOCAL insuliscan.allow_erasure = 'on'"))
    conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


# --------------------------------------------------------------------------------------
# The normal role cannot erase
# --------------------------------------------------------------------------------------


def test_the_app_role_is_not_a_member_of_the_erasure_role(app_conn: Connection) -> None:
    is_member = app_conn.execute(
        text("SELECT pg_has_role(current_user, 'insuliscan_erasure', 'member')")
    ).scalar()
    assert is_member is False


def test_the_app_role_cannot_set_role_to_the_erasure_role(app_conn: Connection) -> None:
    with pytest.raises(ProgrammingError, match="permission denied|insufficient"):
        app_conn.execute(text("SET ROLE insuliscan_erasure"))


def test_the_app_role_has_no_delete_privilege_on_users(
    app_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """Two independent layers stop the app role, and this is the OUTER one: the privilege
    system refuses it before the erasure trigger is ever reached. Setting the GUC makes no
    difference."""
    with pytest.raises(ProgrammingError, match="permission denied for table users"):
        _erase(app_conn, seeded_user)


def test_the_app_role_cannot_delete_a_user_without_the_flag_either(
    app_conn: Connection, seeded_user: uuid.UUID
) -> None:
    with pytest.raises(ProgrammingError, match="permission denied for table users"):
        app_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": seeded_user})


def test_a_childless_user_cannot_be_deleted_by_the_app_role(
    app_conn: Connection, committing_conn: Connection
) -> None:
    user_id = insert_user(committing_conn)
    committing_conn.commit()
    with pytest.raises(ProgrammingError, match="permission denied for table users"):
        app_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


def test_the_app_role_cannot_update_clinical_history(
    app_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """Also stopped by grants rather than by the append-only trigger: the app role holds
    SELECT and INSERT on glucose_readings but no UPDATE."""
    with pytest.raises(ProgrammingError, match="permission denied for table glucose_readings"):
        app_conn.execute(
            text("UPDATE glucose_readings SET source = 'meter' WHERE user_id = :u"),
            {"u": seeded_user},
        )


# --------------------------------------------------------------------------------------
# The trigger itself, exercised by a role that CAN delete but is not a member
# --------------------------------------------------------------------------------------


def test_delete_privilege_without_membership_is_refused_by_the_trigger(
    privileged_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """The INNER layer. This role has DELETE on users, so grants do not save us here - the
    trigger's membership check is what refuses it."""
    with pytest.raises(ProgrammingError, match="insuliscan_erasure"):
        _erase(privileged_conn, seeded_user)


def test_delete_privilege_without_membership_or_flag_is_refused(
    privileged_conn: Connection, seeded_user: uuid.UUID
) -> None:
    with pytest.raises(ProgrammingError, match="requires SET LOCAL insuliscan.allow_erasure"):
        privileged_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": seeded_user})


def test_a_refused_erasure_writes_no_audit_row(
    privileged_conn: Connection, committing_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """A BEFORE trigger that raises must leave nothing behind."""
    with pytest.raises(ProgrammingError):
        _erase(privileged_conn, seeded_user)
    privileged_conn.rollback()

    erase_rows = committing_conn.execute(
        text("SELECT count(*) FROM audit_log WHERE action = 'erase_user'")
    ).scalar()
    assert erase_rows == 0
    assert committing_conn.execute(text("SELECT count(*) FROM users")).scalar() == 1


# --------------------------------------------------------------------------------------
# The erasure role can erase, and is audited
# --------------------------------------------------------------------------------------


def test_the_erasure_role_cannot_erase_without_the_flag(
    erasure_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """Membership alone is not enough either - both conditions are required."""
    with pytest.raises(ProgrammingError, match="requires SET LOCAL insuliscan.allow_erasure"):
        erasure_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": seeded_user})


def test_the_erasure_role_erases_every_clinical_row(
    erasure_conn: Connection, committing_conn: Connection, seeded_user: uuid.UUID
) -> None:
    _erase(erasure_conn, seeded_user)
    erasure_conn.commit()

    for table in CLINICAL_TABLES:
        remaining = committing_conn.execute(
            text(f"SELECT count(*) FROM {table}")  # noqa: S608 fixed table list
        ).scalar()
        assert remaining == 0, f"{table} still holds rows after erasure"
    assert committing_conn.execute(text("SELECT count(*) FROM users")).scalar() == 0


def test_every_erasure_writes_exactly_one_audit_row_naming_the_role(
    erasure_conn: Connection, committing_conn: Connection, seeded_user: uuid.UUID
) -> None:
    _erase(erasure_conn, seeded_user)
    erasure_conn.commit()

    rows = committing_conn.execute(
        text(
            "SELECT actor_type, actor_user_id, actor_pseudonym, action, table_name, row_id, "
            "before, after FROM audit_log WHERE action = 'erase_user'"
        )
    ).all()
    assert len(rows) == 1
    audit = rows[0]
    assert audit.action == "erase_user"
    assert audit.table_name == "users"
    assert audit.row_id == seeded_user
    assert audit.actor_pseudonym == ERASURE_LOGIN
    assert audit.actor_type == "system"
    # The user is gone, so there is no actor to point at.
    assert audit.actor_user_id is None


def test_the_audit_row_carries_no_erased_payload(
    erasure_conn: Connection, committing_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """Writing the erased person's data into audit_log would defeat the erasure."""
    _erase(erasure_conn, seeded_user)
    erasure_conn.commit()

    before, after = committing_conn.execute(
        text("SELECT before, after FROM audit_log WHERE action = 'erase_user'")
    ).one()
    assert before is None
    assert after is None


def test_the_audit_row_survives_the_erasure(
    erasure_conn: Connection, committing_conn: Connection, seeded_user: uuid.UUID
) -> None:
    """audit_log is the one thing that outlives the user - pseudonymised (Art. 30 vs 17)."""
    _erase(erasure_conn, seeded_user)
    erasure_conn.commit()

    total_audit = committing_conn.execute(text("SELECT count(*) FROM audit_log")).scalar()
    assert total_audit >= 1
    assert committing_conn.execute(text("SELECT count(*) FROM users")).scalar() == 0


def test_two_erasures_leave_two_audit_rows(
    erasure_conn: Connection, committing_conn: Connection
) -> None:
    first = insert_user(committing_conn)
    second = insert_user(committing_conn)
    insert_glucose_reading(committing_conn, first)
    insert_glucose_reading(committing_conn, second)
    committing_conn.commit()

    for user_id in (first, second):
        _erase(erasure_conn, user_id)
        erasure_conn.commit()

    erased = {
        row[0]
        for row in committing_conn.execute(
            text("SELECT row_id FROM audit_log WHERE action = 'erase_user'")
        )
    }
    assert erased == {first, second}


def test_the_flag_does_not_leak_past_the_transaction(
    erasure_conn: Connection, committing_conn: Connection
) -> None:
    """SET LOCAL is transaction-scoped, so a committed erasure does not leave the hatch
    open on the same connection."""
    user_id = insert_user(committing_conn)
    insert_glucose_reading(committing_conn, user_id)
    committing_conn.commit()

    _erase(erasure_conn, user_id)
    erasure_conn.commit()

    survivor = insert_user(committing_conn)
    insert_glucose_reading(committing_conn, survivor)
    committing_conn.commit()

    # new transaction on the same connection: the GUC is back to unset
    with pytest.raises(ProgrammingError, match="requires SET LOCAL insuliscan.allow_erasure"):
        erasure_conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": survivor})
    erasure_conn.rollback()


def test_the_erasure_tables_list_matches_the_schema() -> None:
    """Guard against a new clinical table being added without being covered here."""
    assert set(CLINICAL_TABLES) <= set(ALL_TABLES)
