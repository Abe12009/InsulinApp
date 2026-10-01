"""The current_* views hide superseded rows while the base tables keep them.

This is the guard against the footgun ADR 0004 predicted: "latest glucose" is not the newest
row, it is the newest row that nothing corrects.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import Connection, text

from insuliscan_api.models import CURRENT_VIEWS
from tests.conftest import (
    T0,
    insert_consent,
    insert_dose_calculation,
    insert_glucose_reading,
    insert_injection,
    insert_meal,
    insert_parameter_set,
    insert_user,
    insert_weight_measurement,
)

MIN = 60_000


def _count(conn: Connection, relation: str, user_id: uuid.UUID) -> int:
    return conn.execute(
        text(f"SELECT count(*) FROM {relation} WHERE user_id = :u"),  # noqa: S608 fixed names
        {"u": user_id},
    ).scalar()


def _ids(conn: Connection, relation: str, user_id: uuid.UUID) -> set[uuid.UUID]:
    return {
        row[0]
        for row in conn.execute(
            text(f"SELECT id FROM {relation} WHERE user_id = :u"),  # noqa: S608 fixed names
            {"u": user_id},
        )
    }


#: table -> factory(conn, user_id, **over) for each correctable table.
Factory = Callable[..., uuid.UUID]


def _dose_factory(conn: Connection, user_id: uuid.UUID, **over: object) -> uuid.UUID:
    # Reuse the user's existing parameter set: a second one would collide on
    # uq_parameter_sets_user_id_version, and a correction chain needs several doses.
    set_id = (
        over.pop("parameter_set_id", None)
        or conn.execute(
            text("SELECT id FROM parameter_sets WHERE user_id = :u LIMIT 1"), {"u": user_id}
        ).scalar()
        or insert_parameter_set(conn, user_id)
    )
    return insert_dose_calculation(conn, user_id, set_id, **over)


FACTORIES: dict[str, Factory] = {
    "weight_measurements": lambda conn, user_id, **over: insert_weight_measurement(
        conn, user_id, over.pop("weight_kg", 80), **over
    ),
    "glucose_readings": insert_glucose_reading,
    "meals": insert_meal,
    "dose_calculations": _dose_factory,
    "injections": insert_injection,
    "consents": insert_consent,
}


@pytest.mark.parametrize("table", list(CURRENT_VIEWS), ids=list(CURRENT_VIEWS))
def test_a_corrected_row_leaves_the_view_but_stays_in_the_base_table(
    conn: Connection, table: str
) -> None:
    view = CURRENT_VIEWS[table]
    factory = FACTORIES[table]
    user_id = insert_user(conn)

    original = factory(conn, user_id)
    assert _ids(conn, view, user_id) == {original}

    corrected = factory(conn, user_id, correction_of_id=original)

    # the view shows only the correction...
    assert _ids(conn, view, user_id) == {corrected}
    # ...while history is intact in the base table
    assert _ids(conn, table, user_id) == {original, corrected}


@pytest.mark.parametrize("table", list(CURRENT_VIEWS), ids=list(CURRENT_VIEWS))
def test_a_correction_chain_leaves_exactly_one_current_row(
    conn: Connection, table: str
) -> None:
    """A corrected by B corrected by C: only C is current, all three are retained."""
    view = CURRENT_VIEWS[table]
    factory = FACTORIES[table]
    user_id = insert_user(conn)

    first = factory(conn, user_id)
    second = factory(conn, user_id, correction_of_id=first)
    third = factory(conn, user_id, correction_of_id=second)

    assert _ids(conn, view, user_id) == {third}
    assert _ids(conn, table, user_id) == {first, second, third}


def test_uncorrected_rows_all_remain_current(conn: Connection) -> None:
    """The view filters corrections, not history: three independent readings all show."""
    user_id = insert_user(conn)
    ids = {
        insert_glucose_reading(conn, user_id, measured_at=T0, value_mgdl=120, entered_value=120),
        insert_glucose_reading(conn, user_id, measured_at=T0, value_mgdl=150, entered_value=150),
        insert_glucose_reading(conn, user_id, measured_at=T0, value_mgdl=180, entered_value=180),
    }
    assert _ids(conn, "current_glucose_readings", user_id) == ids


def test_the_view_exposes_the_full_base_row(conn: Connection) -> None:
    """SELECT t.* - so a reader loses nothing by going through the view."""
    user_id = insert_user(conn)
    insert_glucose_reading(conn, user_id, value_mgdl=180, entered_value=180, source="meter")
    base_columns = {
        row[0]
        for row in conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'glucose_readings'"
            )
        )
    }
    view_columns = {
        row[0]
        for row in conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'current_glucose_readings'"
            )
        )
    }
    assert view_columns == base_columns


# --------------------------------------------------------------------------------------
# current_consents: latest decision per (user, purpose)
# --------------------------------------------------------------------------------------


def _consent_state(conn: Connection, user_id: uuid.UUID) -> dict[str, bool]:
    return {
        row.purpose: row.granted
        for row in conn.execute(
            text("SELECT purpose, granted FROM current_consents WHERE user_id = :u"),
            {"u": user_id},
        )
    }


def test_withdrawal_is_a_new_row_that_wins(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_consent(conn, user_id, granted=True, decided_at=T0)
    insert_consent(conn, user_id, granted=False, decided_at=T0.replace(hour=13))

    assert _consent_state(conn, user_id) == {"health_data_processing": False}
    # both decisions are retained
    assert _count(conn, "consents", user_id) == 2
    assert _count(conn, "current_consents", user_id) == 1


def test_a_regrant_after_a_withdrawal_wins(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_consent(conn, user_id, granted=True, decided_at=T0)
    insert_consent(conn, user_id, granted=False, decided_at=T0.replace(hour=13))
    insert_consent(conn, user_id, granted=True, decided_at=T0.replace(hour=14))

    assert _consent_state(conn, user_id) == {"health_data_processing": True}
    assert _count(conn, "consents", user_id) == 3
    assert _count(conn, "current_consents", user_id) == 1


def test_purposes_are_independent(conn: Connection) -> None:
    user_id = insert_user(conn)
    insert_consent(conn, user_id, granted=True, purpose="health_data_processing")
    insert_consent(conn, user_id, granted=True, purpose="carb_model_training")
    insert_consent(
        conn,
        user_id,
        granted=False,
        purpose="carb_model_training",
        decided_at=T0.replace(hour=13),
    )
    insert_consent(conn, user_id, granted=False, purpose="analytics")

    assert _consent_state(conn, user_id) == {
        "health_data_processing": True,
        "carb_model_training": False,
        "analytics": False,
    }


def test_on_an_exact_timestamp_tie_withdrawal_wins(conn: Connection) -> None:
    """Fail closed. Two decisions at the same instant must not resolve to 'granted'."""
    user_id = insert_user(conn)
    insert_consent(conn, user_id, granted=True, decided_at=T0, received_at=T0)
    insert_consent(conn, user_id, granted=False, decided_at=T0, received_at=T0)

    assert _consent_state(conn, user_id) == {"health_data_processing": False}


def test_a_mis_recorded_consent_is_excluded_by_its_correction(conn: Connection) -> None:
    """correction_of_id fixes a bad row; it is not the same thing as a withdrawal."""
    user_id = insert_user(conn)
    # recorded against the wrong purpose, then corrected
    wrong = insert_consent(conn, user_id, granted=True, purpose="research")
    insert_consent(
        conn,
        user_id,
        granted=True,
        purpose="research",
        correction_of_id=wrong,
        consent_text_version="2026-10-01-v2",
    )

    current = conn.execute(
        text(
            "SELECT consent_text_version FROM current_consents "
            "WHERE user_id = :u AND purpose = 'research'"
        ),
        {"u": user_id},
    ).all()
    assert [row.consent_text_version for row in current] == ["2026-10-01-v2"]


def test_a_user_with_no_consent_rows_has_no_current_consents(conn: Connection) -> None:
    """Absence is not a grant: nothing to read means nothing was agreed."""
    user_id = insert_user(conn)
    assert _consent_state(conn, user_id) == {}
