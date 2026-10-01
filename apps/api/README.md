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
tests/                    migration + constraint tests against a real PostgreSQL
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

uv run pytest -v          # creates/recreates insuliscan_test, migrates it, runs the suite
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
`audit_log` is append-only and survives user erasure pseudonymised.

See [docs/erd.md](../../docs/erd.md) for the diagram and
[ADR 0004](../../docs/adr/0004-append-only-and-versioned-parameters.md) for why.

## Gotchas

- **An overnight schedule band is two rows.** 22:00–06:00 is `[1320,1440)` and `[0,360)`.
- **Reads must exclude corrected rows.** "Latest reading" is the newest row that nothing
  else corrects via `correction_of_id` — not simply the newest row.
- **A parameter set with no segments fails at COMMIT**, not at INSERT. The coverage check is
  deferred so that a schedule can be built one segment at a time.
- **Deleting a user needs the erasure flag:**
  `SET LOCAL insuliscan.allow_erasure = 'on'` inside the transaction, or the append-only
  trigger blocks the cascade.
- **Client ids have no server default.** A client that forgets to generate one fails loudly
  rather than silently losing replay protection.
