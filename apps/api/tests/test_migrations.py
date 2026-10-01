"""The migration applies to a clean database, creates everything it should, and reverses."""

from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text

from insuliscan_api import models
from insuliscan_api.db import metadata
from tests.conftest import ALL_TABLES, alembic_config

EXPECTED_TRIGGERS = {
    "trg_profiles_updated_at",
    "trg_weight_change_prompts_updated_at",
    "trg_parameter_segments_coverage",
    "trg_parameter_sets_coverage",
    "trg_users_erasure_audit",
    *(f"trg_{table}_append_only" for table in models.APPEND_ONLY_TABLES),
}

EXPECTED_FUNCTIONS = {
    "forbid_update_delete",
    "check_parameter_set_coverage",
    "set_updated_at",
    "log_user_erasure",
}

EXPECTED_VIEWS = set(models.CURRENT_VIEWS.values())

EXPECTED_ROLES = {models.APP_ROLE, models.ERASURE_ROLE}


def test_every_table_exists(migrated_engine: Engine) -> None:
    present = set(inspect(migrated_engine).get_table_names())
    assert set(ALL_TABLES) <= present
    assert set(metadata.tables) <= present


def test_every_current_view_exists(migrated_engine: Engine) -> None:
    present = set(inspect(migrated_engine).get_view_names())
    assert EXPECTED_VIEWS <= present


def test_the_views_are_not_mistaken_for_tables(migrated_engine: Engine) -> None:
    """A view in get_table_names() would make the drift test want to drop it."""
    assert EXPECTED_VIEWS & set(inspect(migrated_engine).get_table_names()) == set()


def test_the_roles_exist_and_the_app_role_cannot_erase(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        found = {
            row[0]
            for row in conn.execute(
                text("SELECT rolname FROM pg_roles WHERE rolname LIKE 'insuliscan%'")
            )
        }
        assert EXPECTED_ROLES <= found
        # The app role must NOT be a member of the erasure role, now or ever.
        app_can_erase = conn.execute(
            text("SELECT pg_has_role(:app, :erasure, 'member')"),
            {"app": models.APP_ROLE, "erasure": models.ERASURE_ROLE},
        ).scalar()
        assert app_can_erase is False


def test_the_erasure_role_grant_is_not_admin_option(migrated_engine: Engine) -> None:
    """With ADMIN OPTION the app role could grant itself the erasure role."""
    with migrated_engine.connect() as conn:
        admin_grants = conn.execute(
            text(
                "SELECT count(*) FROM pg_auth_members m "
                "JOIN pg_roles r ON r.oid = m.roleid "
                "WHERE r.rolname = :erasure AND m.admin_option"
            ),
            {"erasure": models.ERASURE_ROLE},
        ).scalar()
        assert admin_grants == 0


def test_btree_gist_extension_installed(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        installed = conn.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
        ).scalar()
    assert installed == 1, "the exclusion constraint on parameter_segments needs btree_gist"


def test_expected_functions_exist(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        found = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public'"
                )
            )
        }
    assert EXPECTED_FUNCTIONS <= found


def test_expected_triggers_exist(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        found = {
            row[0]
            for row in conn.execute(
                text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
            )
        }
    assert EXPECTED_TRIGGERS <= found


def test_coverage_trigger_is_deferred(migrated_engine: Engine) -> None:
    """If it were not deferred, a schedule could not be inserted one segment at a time."""
    with migrated_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tgname, tgdeferrable, tginitdeferred FROM pg_trigger "
                "WHERE tgname LIKE '%_coverage'"
            )
        ).all()
    assert rows, "coverage triggers not found"
    for name, deferrable, initially_deferred in rows:
        assert deferrable, f"{name} must be DEFERRABLE"
        assert initially_deferred, f"{name} must be INITIALLY DEFERRED"


def test_exclusion_constraint_exists(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        contype = conn.execute(
            text("SELECT contype FROM pg_constraint WHERE conname = :name"),
            {"name": "ex_parameter_segments_no_overlap"},
        ).scalar()
    assert contype == "x", "parameter_segments must carry an EXCLUDE constraint"


def test_generated_columns_are_stored(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.table_name, c.column_name, c.is_generated "
                "FROM information_schema.columns c "
                "JOIN information_schema.tables t "
                "  ON t.table_name = c.table_name AND t.table_schema = c.table_schema "
                "WHERE c.column_name IN ('manual_override', 'change_pct') "
                # the current_* views expose the same columns, un-generated
                "  AND t.table_type = 'BASE TABLE'"
            )
        ).all()
    assert {(t, c): g for t, c, g in rows} == {
        ("meals", "manual_override"): "ALWAYS",
        ("weight_change_prompts", "change_pct"): "ALWAYS",
    }


def test_models_match_the_migrated_schema(migrated_engine: Engine) -> None:
    """Guard against drift between models.py and the migration.

    Scoped to tables, columns, nullability and types. CHECK constraints, the exclusion
    constraint and the triggers live only in the migration by design (see models.py), and
    Alembic's autogenerate cannot round-trip them, so comparing them here would produce
    permanent false positives.
    """
    interesting = {
        "add_table",
        "remove_table",
        "add_column",
        "remove_column",
        "modify_nullable",
        "modify_type",
    }
    with migrated_engine.connect() as conn:
        context = MigrationContext.configure(conn)
        diffs = compare_metadata(context, metadata)

    drift = [d for d in diffs if (d[0] if isinstance(d, tuple) else "") in interesting]
    assert drift == [], f"models.py has drifted from the migration: {drift}"


def test_downgrade_removes_everything(database_url: str, migrated_engine: Engine) -> None:
    """Runs on a throwaway copy so the session's migrated database survives."""
    from sqlalchemy.engine import make_url

    scratch_name = "insuliscan_test_downgrade"
    admin_url = make_url(database_url).set(database="postgres").render_as_string(
        hide_password=False
    )
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{scratch_name}"')
            conn.exec_driver_sql(f'CREATE DATABASE "{scratch_name}"')

        scratch_url = make_url(database_url).set(database=scratch_name).render_as_string(
            hide_password=False
        )
        config = alembic_config(scratch_url)
        command.upgrade(config, "head")

        scratch = create_engine(scratch_url)
        assert set(ALL_TABLES) <= set(inspect(scratch).get_table_names())
        # 0002 -> 0001 -> 0002 must round-trip before the full teardown.
        command.downgrade(config, "0001")
        command.upgrade(config, "head")
        command.downgrade(config, "base")
        with scratch.connect() as conn:
            remaining = set(inspect(scratch).get_table_names()) - {"alembic_version"}
            leftover_functions = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT proname FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public'"
                    )
                )
            }
        scratch.dispose()
        assert remaining == set()
        assert leftover_functions & EXPECTED_FUNCTIONS == set()
    finally:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        admin.dispose()
