# InsuliScan data model

> **PROTOTYPE — synthetic data only.** See [data-protection.md](data-protection.md) before
> any real data goes near this schema.

Four groups, and the arrows only ever point one way: identity → parameters → events → meta.
Nothing in the server computes a dose; it stores what the on-device engine produced
([ADR 0002](adr/0002-on-device-dosing-engine.md)).

```mermaid
erDiagram
    users ||--o| profiles : "has"
    users ||--o{ weight_measurements : "records"
    users ||--o{ parameter_sets : "versions"
    users ||--o{ glucose_readings : "records"
    users ||--o{ meals : "logs"
    users ||--o{ dose_calculations : "asked for"
    users ||--o{ injections : "took"
    users ||--o{ weight_change_prompts : "was prompted"
    users ||--o{ consents : "decided"
    users |o--o{ audit_log : "acted (SET NULL on erasure)"

    parameter_sets ||--|{ parameter_segments : "24h schedule"
    parameter_sets |o--o{ parameter_sets : "supersedes"
    parameter_sets ||--o{ dose_calculations : "was in force for"

    glucose_readings |o--o{ dose_calculations : "input to"
    meals |o--o{ dose_calculations : "input to"
    dose_calculations |o--o{ injections : "suggested"

    weight_measurements ||--o{ weight_change_prompts : "baseline / current"
    parameter_sets |o--o{ weight_change_prompts : "resulted in"

    glucose_readings |o--o{ glucose_readings : "corrected by"
    meals |o--o{ meals : "corrected by"
    dose_calculations |o--o{ dose_calculations : "recalculated by"
    injections |o--o{ injections : "corrected by"
    weight_measurements |o--o{ weight_measurements : "corrected by"
    consents |o--o{ consents : "corrected by"

    users {
        uuid id PK
        text auth_subject UK
        text email UK
        text preferred_glucose_unit "mg_dl | mmol_l"
        timestamptz erasure_requested_at "nullable"
    }

    profiles {
        uuid user_id PK_FK
        text sex
        date birth_date
        numeric height_cm
        text diabetes_type "nullable"
        timestamptz updated_at "MUTABLE table"
    }

    weight_measurements {
        uuid id PK "client-generated"
        uuid user_id FK
        numeric weight_kg
        timestamptz measured_at "device clock"
        timestamptz received_at "server clock"
        uuid correction_of_id FK "nullable"
    }

    parameter_sets {
        uuid id PK
        uuid user_id FK
        int version UK "unique per user"
        timestamptz effective_from UK "no effective_until - immutable"
        text insulin_type
        numeric pen_increment "0.5 | 1.0"
        int iob_duration_minutes "180-300"
        text iob_model "bilinear | linear"
        text iob_subtraction_policy "correction_only"
        numeric hypo_threshold_mgdl
        numeric soft_cap_units
        text created_by "user | clinician | system"
        uuid supersedes_id FK "nullable"
    }

    parameter_segments {
        uuid id PK
        uuid parameter_set_id FK
        int4range day_minutes "EXCLUDE overlap; segments sum to 1440"
        numeric icr
        numeric isf
        numeric target_glucose_mgdl
    }

    glucose_readings {
        uuid id PK
        uuid user_id FK
        numeric value_mgdl "canonical, 10-1000"
        numeric entered_value "as typed"
        text entered_unit "mg_dl | mmol_l"
        text source "manual | cgm | meter"
        numeric trend_mgdl_per_min "CGM only"
        timestamptz measured_at "device clock"
        timestamptz received_at "server clock"
        bigint client_clock_skew_ms "nullable"
    }

    meals {
        uuid id PK
        uuid user_id FK
        timestamptz eaten_at
        text photo_object_key "object store, no blobs"
        bytea photo_sha256
        numeric cv_estimated_carbs_g "ML output"
        text cv_model_version "required with an estimate"
        numeric cv_confidence
        numeric confirmed_carbs_g "HUMAN confirmed - the only value the engine accepts"
        boolean manual_override "GENERATED"
        numeric protein_g
        numeric fat_g
        numeric fiber_g
        numeric calories_kcal
    }

    dose_calculations {
        uuid id PK
        uuid user_id FK
        uuid parameter_set_id FK "settings in force"
        text engine_version "NOT NULL, non-blank"
        jsonb engine_inputs "all required DoseInput keys"
        text iob_model
        text iob_subtraction_policy
        int iob_duration_minutes
        text outcome "RECOMMENDATION | REQUIRES_HARD_CONFIRMATION | LOCKOUT | REFUSED"
        text reason_code "nullable only for RECOMMENDATION"
        numeric dose_units "NULL for LOCKOUT / REFUSED"
        jsonb breakdown "NULL for LOCKOUT / REFUSED"
        text_array warnings "BELOW_TARGET_WITH_IOB"
        timestamptz calculated_at "the engine's now"
    }

    injections {
        uuid id PK
        uuid user_id FK
        uuid dose_calculation_id FK "nullable - may inject without asking"
        numeric units "greater than 0, max 100"
        text insulin_type
        text body_site
        numeric body_map_x
        numeric body_map_y
        timestamptz injected_at
    }

    weight_change_prompts {
        uuid id PK
        uuid user_id FK
        uuid baseline_measurement_id FK
        uuid current_measurement_id FK
        numeric baseline_weight_kg
        numeric current_weight_kg
        numeric change_pct "GENERATED, abs >= 3"
        text response "pending | acknowledged | dismissed | parameters_updated"
        timestamptz responded_at
        uuid resulting_parameter_set_id FK "nullable"
    }

    consents {
        uuid id PK
        uuid user_id FK
        text purpose "health_data_processing | meal_photo_storage | carb_model_training | analytics | clinician_sharing | research | marketing_communications"
        text consent_text_version "which wording the user saw"
        text consent_text_locale "fr-MA | ar-MA | en"
        boolean granted "withdrawal is a NEW ROW with false"
        timestamptz decided_at "device clock"
        timestamptz received_at "server clock"
        uuid correction_of_id FK "nullable - fixes a mis-recorded row"
    }

    audit_log {
        bigint id PK
        timestamptz occurred_at
        text actor_type
        uuid actor_user_id FK "NULL after erasure"
        text actor_pseudonym "survives erasure"
        text action
        text table_name
        uuid row_id
        jsonb before
        jsonb after
    }
```

## Reading the diagram

**Append-only** (`weight_measurements`, `parameter_sets`, `parameter_segments`,
`glucose_readings`, `meals`, `dose_calculations`, `injections`, `consents`, `audit_log`): a
trigger rejects UPDATE and DELETE. The self-references labelled *corrected by* are how history is
fixed — a new row pointing at the original. See
[ADR 0004](adr/0004-append-only-and-versioned-parameters.md).

**Read through the `current_*` views, never the base tables.** Because a correction is a new row,
the newest row is not necessarily the current one. One view per correctable table —
`current_glucose_readings`, `current_meals`, `current_injections`, `current_dose_calculations`,
`current_weight_measurements`, `current_consents` — hides anything another row corrects.
`current_consents` also reduces to one decision per `(user_id, purpose)`: a **withdrawal wins if
it is later on either** `decided_at` or `received_at`, and a **grant counts only if one grant row is
later on both** (migration 0003). Equal timestamps resolve to withdrawn. There is deliberately **no** `current_parameter_sets`: "current" there depends on when
you ask, not on the rows. See [ADR 0005](adr/0005-consent-views-and-erasure-roles.md).

**Erasure is role-gated.** Deleting a `users` row needs both
`SET LOCAL insuliscan.allow_erasure = 'on'` and membership of the `insuliscan_erasure` role,
which `insuliscan_app` is never granted. A `BEFORE DELETE` trigger writes one `audit_log` row per
erasure naming the role, with no payload.

**Consent: two different mechanisms.** `granted = false` is a *new decision* — a withdrawal.
`correction_of_id` fixes a *mis-recorded row*. The table records what the user was shown and
answered; it does **not** assert that consent is the lawful basis for anything (see
`data-protection.md` §5).

**Mutable** (`users`, `profiles`, `weight_change_prompts`): demographics change and a prompt's
response arrives later. Changes belong in `audit_log`.

**Two clocks, never conflated.** `measured_at` / `eaten_at` / `injected_at` / `calculated_at`
come from the phone; `received_at` is the server's. `client_clock_skew_ms` is the client's own
estimate of its offset, which makes a bad device clock auditable after the fact — the dosing
engine cannot detect one (dosing-engine SR-16).

**The ML firewall.** `meals.cv_estimated_carbs_g` is a model output and
`meals.confirmed_carbs_g` is what a human agreed to. Only the confirmed figure reaches
`dose_calculations.engine_inputs`, and the engine refuses outright if the confirmation flag is
absent. The pair is kept so the gap between the two is measurable.
