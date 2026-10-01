# apps/api — schema and migrations

> **PROTOTYPE — synthetic data only.** Not validated for clinical use. See the
> [repository README](../../README.md) and [docs/data-protection.md](../../docs/data-protection.md).

This directory holds the PostgreSQL schema, the SQLAlchemy models and the Alembic migrations.
**There are no endpoints yet** — no FastAPI app, no auth, no sync algorithm.

**The server never computes a dose.** It stores what the on-device engine produced, in enough
detail to re-run it years later ([ADR 0002](../../docs/adr/0002-on-device-dosing-engine.md)).

## Layout

```
insuliscan_api/db.py      URL resolution, constraint naming convention, declarative base
insuliscan_api/models.py  tables, columns, types, keys, indexes
alembic/versions/0001_*   the schema as explicit SQL, including triggers and the
                          exclusion constraint
alembic/versions/0002_*   consents, the current_* views, and the erasure role model
tests/                    migration, constraint, view and erasure tests against a real
                          PostgreSQL
```

**Where the rules live:** CHECK constraints, the exclusion constraint and the triggers are in the
**migration**, not in `models.py`. Duplicating ~40 CHECK expressions in both places would add a
second place to get them wrong with nothing reading them. `models.py` is the shape; the migration
is the law; `tests/test_constraints.py` proves the database enforces it. A drift test keeps the
two in step on tables, columns, types and nullability.

## Running

Requires a real PostgreSQL — the schema uses an exclusion constraint, a deferred constraint
trigger, generated columns and `int4range`. SQLite cannot stand in.

```bash
uv sync

# Point at a server. Default: postgres:postgres@localhost:5432
export ADMIN_DATABASE_URL=postgresql+psycopg://postgres:yourpassword@localhost:5432/postgres

uv run pytest -q          # creates/recreates insuliscan_test, migrates it, runs the suite
```

`DATABASE_URL` overrides the target database entirely and skips the create/drop step — use it
to run against a database you manage yourself.

Applying the migration to a real database:

```bash
DATABASE_URL=postgresql+psycopg://... uv run alembic upgrade head
```

The URL is never stored in `alembic.ini`.

## Schema in one paragraph

`users` → `profiles` (1:1, mutable) and a `weight_measurements` history. Therapy settings are
immutable, versioned `parameter_sets`, each with `parameter_segments` covering all 1440 minutes of
the day with no gaps or overlaps. Clinical events — `glucose_readings`, `meals`,
`dose_calculations`, `injections` — are append-only, keyed by client-generated UUIDs for
offline-first sync, with the device clock and the server's `received_at` in separate columns.
`dose_calculations` is the reproducibility record. `weight_change_prompts` implements the 3% rule.
`consents` is append-only per purpose, with withdrawal as a new row. `audit_log` is append-only
and survives user erasure pseudonymised.

See [docs/erd.md](../../docs/erd.md) for the diagram,
[ADR 0004](../../docs/adr/0004-append-only-and-versioned-parameters.md) for append-only and
versioned parameters, and
[ADR 0005](../../docs/adr/0005-consent-views-and-erasure-roles.md) for consents, the views and
the erasure roles.

## Reads go through the `current_*` views. Always.

**Application code must never `SELECT` from `glucose_readings`, `meals`, `injections`,
`dose_calculations`, `weight_measurements` or `consents` directly.** Because a correction is a new
row pointing at the original (ADR 0004), the newest row is not necessarily the current one — and
reading a superseded glucose value is exactly the kind of mistake that ends in a wrong dose.

| Read this | Not this |
|---|---|
| `current_glucose_readings` | `glucose_readings` |
| `current_meals` | `meals` |
| `current_injections` | `injections` |
| `current_dose_calculations` | `dose_calculations` |
| `current_weight_measurements` | `weight_measurements` |
| `current_consents` | `consents` |

Each view hides any row that another row names via `correction_of_id`, chains included. Writes
still go to the base tables — the views are for reading.

`current_consents` additionally returns **one row per `(user_id, purpose)`**, the latest decision.
On an exact timestamp tie it fails closed: withdrawal wins. A purpose with no row at all means
nothing was agreed — absence is not a grant.

There is deliberately **no `current_parameter_sets`**: "current" there means the greatest
`effective_from <= now()`, which depends on when you ask rather than on the rows, so a view would
look authoritative and be wrong. Query it with an explicit instant.

This rule is currently enforced by documentation, not by privileges — see open question 14 in
[docs/data-protection.md](../../docs/data-protection.md).

## Roles

Migration 0002 creates two cluster-wide NOLOGIN group roles:

- **`insuliscan_app`** — what the application connects as. SELECT/INSERT on the tables, SELECT on
  the views, UPDATE on the three mutable tables (`users`, `profiles`, `weight_change_prompts`).
  No UPDATE or DELETE on clinical history, and **no membership of `insuliscan_erasure`**.
- **`insuliscan_erasure`** — the only role that can run an erasure. SELECT/DELETE on `users`
  (the FK cascade needs no further grants) and INSERT on `audit_log`.

Never grant `insuliscan_erasure` to `insuliscan_app`, and never grant either WITH ADMIN OPTION.

## Erasing a user

```sql
BEGIN;
  SET LOCAL insuliscan.allow_erasure = 'on';
  DELETE FROM users WHERE id = :user_id;   -- cascades to every clinical table
COMMIT;
```

Both conditions are required: the setting **and** membership of `insuliscan_erasure`. The database
writes one `erase_user` row to `audit_log` naming the role, with no payload. A refused erasure
writes nothing. See [ADR 0005](../../docs/adr/0005-consent-views-and-erasure-roles.md).

## Gotchas

- **An overnight schedule band is two rows.** 22:00–06:00 is `[1320,1440)` and `[0,360)`.
- **Reads must exclude corrected rows** — use the views above.
- **Withdrawing consent is a new row, not an update.** `granted = false`. `correction_of_id` is
  for a *mis-recorded* row and is a different thing entirely.
- **Adding a column to a base table means recreating its view** in the same migration:
  `SELECT t.*` is expanded at CREATE time. The drift test does not catch this.
- **`downgrade` leaves the roles behind.** Roles are cluster-wide, so dropping them could break
  another database in the same cluster.
- **A parameter set with no segments fails at COMMIT**, not at INSERT. The coverage check is
  deferred so that a schedule can be built one segment at a time.
- **Client ids have no server default.** A client that forgets to generate one fails loudly
  rather than silently losing replay protection.
