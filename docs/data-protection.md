# Data protection — schema view

> **This is an engineering document, not legal advice.** It describes what the schema does and
> what the law appears to require *of the schema*. Every item marked **OPEN** needs a decision
> from a qualified data-protection lawyer and, for Morocco, from the CNDP process — not from
> this repository. Nothing here is a legal conclusion.
>
> **The prototype holds synthetic data only.** No real patient data may enter this schema until
> the OPEN items below are closed.

Scope: `apps/api` PostgreSQL schema, plus the meal-photograph questions in §7 items 16-21 which
come from the CV planning phase ([cv-plan.md](cv-plan.md) §4). Jurisdictions assumed relevant:
**Morocco (Law 09-08)** because that is the intended first market, and **GDPR (EU 2016/679)**
because EU users or EU hosting would bring it in.

## 1. Column classification

Health data under GDPR Art. 4(15) / Art. 9 — "data concerning health" — is the strictest
bucket. In a diabetes app almost every clinical column qualifies, and so does the *existence*
of a row: that a person has `parameter_sets` at all reveals they are an insulin user.

| Table | Columns | Class |
|---|---|---|
| `users` | `email`, `auth_subject` | **Identifying** (direct) |
| `users` | `id`, `locale`, `preferred_glucose_unit`, `created_at` | Operational; `id` is a pseudonymous key |
| `profiles` | `sex`, `birth_date`, `height_cm` | **Identifying** + special-category adjacent (`sex`, age) |
| `profiles` | `diabetes_type`, `diagnosed_on` | **Health data** — a diagnosis |
| `weight_measurements` | `weight_kg`, `measured_at` | **Health data** |
| `parameter_sets` | `insulin_type`, `pen_increment`, `iob_*`, `hypo_threshold_mgdl`, `soft_cap_units` | **Health data** — a therapy prescription |
| `parameter_segments` | `icr`, `isf`, `target_glucose_mgdl` | **Health data** — the most sensitive rows in the database; they *are* the therapy |
| `glucose_readings` | `value_mgdl`, `entered_value`, `trend_*`, `measured_at` | **Health data** |
| `glucose_readings` | `sensor_serial`, `device_id` | **Identifying** (device identifier, Art. 4(1) "online identifier") |
| `meals` | `confirmed_carbs_g`, `cv_estimated_carbs_g`, nutrients, `eaten_at` | **Health data**; also lifestyle/religious inference risk (see §6) |
| `meals` | `photo_object_key`, `photo_sha256` | Pointer to **health data held elsewhere** — the image is in object storage, not here |
| `dose_calculations` | `engine_inputs`, `breakdown`, `dose_units`, `outcome`, `reason_code`, `warnings` | **Health data** — `engine_inputs` embeds glucose, carbs, ICR, ISF |
| `injections` | `units`, `insulin_type`, `body_site`, `body_map_x/y` | **Health data** — medication administration |
| `weight_change_prompts` | weights, `change_pct`, `response` | **Health data** |
| `consents` | `purpose`, `granted`, `decided_at`, `consent_text_version` | **Health data by inference** — a row for `health_data_processing` reveals the person is an insulin user, exactly like `parameter_sets` does |
| `audit_log` | `actor_user_id`, `request_id` | **Identifying**; `before`/`after` may contain **health data** |
| everything | `received_at`, `client_clock_skew_ms` | Operational |

**Consequence for `audit_log`:** its `before`/`after` JSONB can hold copies of health data,
which makes the audit trail itself special-category. It must not be exported to a general
log pipeline. **OPEN:** whether `before`/`after` should store full row snapshots at all, or
only a list of changed column names plus a hash.

**Consequence for `dose_calculations.engine_inputs`:** reproducibility requires storing the
inputs verbatim, so this one JSONB column duplicates glucose and carb values that also live in
their own tables. That is deliberate (ADR 0004) and means any minimisation or redaction job has
to understand JSONB, not just columns.

## 2. Encryption at rest

What the schema already does, independent of the hosting choice:

- No photo blobs. Images live in object storage; the schema holds a key and a SHA-256. The
  image store needs its own encryption and lifecycle policy.
- No password hashes. `auth_subject` is an external identity-provider reference.
- `audit_log.actor_pseudonym` exists so the audit trail can survive erasure without the
  identity (§4).

**OPEN — the actual encryption decision, which cannot be made before hosting is chosen:**

| Option | Protects against | Cost |
|---|---|---|
| Volume / filesystem encryption (e.g. managed-Postgres default) | Stolen disks, discarded hardware | None; invisible to the schema. **Does not** protect against a compromised DB credential or a rogue operator |
| Column-level encryption (pgcrypto or app-side) on health columns | A leaked dump, an over-broad read grant | Loses range queries (`value_mgdl BETWEEN`), index usability, and the CHECK constraints that currently enforce plausibility — encrypted bytes cannot be range-checked |
| Per-user key ("crypto-shredding") | Everything above, plus makes erasure a key deletion | Needs a KMS, and still loses queryability |

This prototype assumes **volume encryption only**, which is the weakest of the three. GDPR
Art. 32 requires measures "appropriate to the risk" and names encryption explicitly; health
data at scale is high risk. **A DPIA (Art. 35) is mandatory here** — large-scale special-category
processing — and the DPIA's conclusion should drive this table, not the reverse.

**OPEN:** TLS is assumed for all connections but is not enforced in the schema; `pg_hba.conf`
must require `hostssl`. Not yet written.

## 3. Retention

The schema records *when* everything arrived (`received_at`) and when it happened (device
clock), which is all a retention job needs. **No retention period is set, because no one has
decided one, and inventing one here would be worse than leaving it blank.**

| Data | Retention | Status |
|---|---|---|
| Clinical events (readings, meals, doses, injections) | ? | **OPEN** — needs clinical input: diabetes history has long-term value, which argues against aggressive deletion, but Art. 5(1)(e) requires a limit. Moroccan health-record conventions may impose a minimum |
| `parameter_sets` / `parameter_segments` | Must outlive every dose that references them | Constrained by design: deleting a set would orphan a dose's traceability |
| `audit_log` | ? | **OPEN** — Art. 30 argues for keeping it; Art. 5(1)(e) argues for a limit. The two pull in opposite directions |
| Meal photos (object storage) | ? | **OPEN** — the highest-volume, highest-risk, lowest-long-term-value data. Strong candidate for the shortest period, e.g. delete the image once carbs are confirmed, keeping only the hash |
| Inactive accounts | ? | **OPEN** |

**OPEN:** is there a legal *minimum* retention for health records in Morocco that conflicts with
a deletion request? If so, erasure must become suppression-plus-retention for those columns, and
§4 changes.

## 4. Erasure and the append-only tension

The clinical tables are append-only (ADR 0004): a trigger rejects UPDATE and DELETE.
GDPR Art. 17 requires erasure. These genuinely conflict, and the conflict is resolved
deliberately rather than by weakening either side.

**The mechanism.** Every clinical FK is `ON DELETE CASCADE` from `users`, and the append-only
trigger has exactly one escape hatch, which since migration 0002 requires **two independent
things**: the transaction-scoped setting *and* membership of a dedicated role the application's
role is never granted.

```sql
BEGIN;
  SET LOCAL insuliscan.allow_erasure = 'on';   -- scoped to this transaction only
  DELETE FROM users WHERE id = :user_id;        -- cascades to every clinical table
COMMIT;
```

- Run as `insuliscan_app`: refused. It holds no `DELETE` on `users` at all, so the privilege
  system stops it before any trigger runs.
- Run as a role that *does* hold `DELETE` but is not in `insuliscan_erasure`: refused by the
  trigger, `insufficient_privilege`. Setting the GUC is not the control; membership is.
- Run as `insuliscan_erasure` without the GUC: also refused. Both are required.

**Every erasure is audited by the database, not by whatever script performs it.** A
`BEFORE DELETE` trigger on `users` writes one `audit_log` row per erasure recording the time,
the erased `user_id`, and the role that did it. Its `before`/`after` payloads are **NULL on
purpose**: copying the erased person's data into the audit trail would defeat the erasure it is
recording. A refused erasure writes nothing.

All of the above is asserted in `apps/api/tests/test_erasure.py`, which connects as real
non-superuser login roles — a superuser passes `pg_has_role()` for every role, so these
controls are invisible on a superuser connection.

**What survives:** `audit_log` rows. `actor_user_id` is `ON DELETE SET NULL` while
`actor_pseudonym` persists, so the record that an action occurred outlives the identity of who
performed it. This is the Art. 30 (records of processing) versus Art. 17 (erasure) trade-off,
made explicitly. **OPEN:** whether a one-way pseudonym is sufficient de-identification here, or
whether `audit_log` rows must also be deleted. If the pseudonym is reversible by anyone holding
the mapping, it is still personal data.

**Out of scope of the cascade, and therefore a gap:** meal photos in object storage, any
read-replica, any backup, and any analytics copy. The database `DELETE` does not reach them.
**OPEN:** backup retention versus erasure — the standard answer is to document that erasure
propagates as backups age out, with a stated maximum lag. That maximum is undecided.

**Art. 20 portability** is served by the same shape: one `user_id` predicate over ten tables
produces a complete, machine-readable export. No exporter is written yet.

## 5. Law 09-08 (Morocco) — what it means for the schema

Law 09-08 on the protection of individuals with regard to the processing of personal data, and
the CNDP (Commission Nationale de contrôle de la protection des Données à caractère Personnel)
as supervisory authority. Points that bear on the schema, each needing confirmation:

- **Health data is sensitive data** and its processing is subject to a stricter regime than
  ordinary declaration — generally **prior authorisation** from the CNDP rather than simple
  notification. **OPEN:** which instrument applies to a consumer diabetes app, and whether a
  clinician's involvement changes it.
- **Consent.** Migration 0002 adds an append-only `consents` table recording, per purpose, the
  wording version the user saw, the locale, whether they granted it, and when. Withdrawal is a
  new row with `granted = false`; the `current_consents` view gives the latest state per
  (user, purpose).

  **The table is deliberately legally neutral and that is the open question.** It records *what
  the user was shown and what they answered*. It does **not** assert that consent is the lawful
  basis for anything: there is no `legal_basis` column, and nothing else in the schema requires
  a granted row before data may be written. **OPEN:** which lawful basis applies to each
  purpose. For `health_data_processing` in a device whose failure mode is a dangerous insulin
  dose, consent may well be the *wrong* basis — consent must be freely withdrawable, and an app
  that stops functioning safely on withdrawal is not offering a free choice. Contract,
  vital interests, or Art. 9(2)(h) may fit better. This is a question for a Moroccan lawyer,
  not an engineering decision, and the schema is built so that either answer costs nothing:
  if consent is not the basis, these rows become evidence of a UX interaction instead.
  **OPEN:** whether the purposes are drawn at the right granularity, and whether
  `health_data_processing` can legitimately be bundled with the others at all.
- **Cross-border transfer** out of Morocco requires CNDP authorisation, and transfers to
  countries without an adequate level of protection are restricted. This is a *hosting*
  decision with a schema consequence: if data must stay in Morocco, a managed Postgres in an
  EU or US region is not available. **OPEN.**
- **Data-subject rights** (access, rectification, objection) broadly parallel GDPR. Note
  **rectification** against append-only: the schema rectifies by inserting a correcting row,
  so the incorrect value remains visible in history. **OPEN:** whether that satisfies a
  rectification request, or whether the superseded value must become unreadable. ADR 0004
  records the engineering reason the original is kept — a dose was suggested on the basis of
  the wrong value, and deleting it would make that dose unexplainable.
- **Declared purpose limits reuse.** Using stored meals or doses to train the carb-estimation
  model is a *different purpose* from delivering the app and probably needs its own basis.
  **OPEN — flagged early because the schema will tempt it:** `meals` plus confirmed carbs is
  exactly a training set.

## 6. Inference risks the schema creates

Worth recording because they are not obvious from column names:

- **`meals` reveals more than carbohydrate.** Meal times plus photos can expose religious
  practice (fasting patterns during Ramadan), which is special-category data under a *different*
  head than health. Nothing in the schema flags this.
- **`injections.body_site` plus timestamps** is a behavioural fingerprint, and the body map is
  unusually personal for what looks like a UI convenience.
- **Absence is information.** A gap in `glucose_readings` suggests non-adherence or a hospital
  stay. Retention policies that delete selectively can create exactly such gaps.
- **`client_clock_skew_ms` and `device_id`** are device fingerprinting surface. They exist for a
  real safety reason (detecting a bad clock after the fact). **OPEN:** whether `device_id`
  should be a rotating per-install value rather than anything hardware-derived.

## 7. Summary of OPEN items

Nothing below is answerable by this repository. **Items 6, 7 and 13 are for a Moroccan lawyer.**

1. Encryption model — volume, column-level, or per-user key — pending hosting + DPIA.
2. DPIA (GDPR Art. 35) — mandatory, not started.
3. Retention periods for clinical events, `audit_log`, photos, inactive accounts.
4. Whether `audit_log` pseudonymisation is sufficient under Art. 17.
5. Backup/replica erasure propagation and its maximum acceptable lag.
6. **Which lawful basis applies to each consent purpose** — and specifically whether consent is
   the *wrong* basis for `health_data_processing`, since consent must be freely withdrawable and
   a dosing app that degrades on withdrawal is not offering a free choice. See §5.
7. **What CNDP instrument is required before any real health data is processed** — simple
   declaration, or prior authorisation for sensitive data — plus any data-residency constraint
   that follows, which is a hosting decision with schema consequences. **Nothing real may be
   stored until this is answered.**
8. Whether insert-a-correction satisfies rectification, or the old value must be destroyed.
9. Legal basis for using stored meals/doses as ML training data (`carb_model_training` records
   the user's answer; it does not establish the basis).
10. Whether `audit_log.before`/`after` should hold full row snapshots or only changed-column
    names plus a hash.
11. Whether a legal minimum retention for health records conflicts with erasure.
12. `pg_hba.conf` requiring `hostssl`; TLS is assumed, not enforced.
13. **GDPR erasure versus medical-device record retention.** These can directly conflict. If
    InsuliScan is ever regulated as a medical device (and a dose-suggesting app plausibly is),
    device regulation tends to demand that records of what the device advised be *retained* —
    for post-market surveillance, incident investigation and liability — while Art. 17 demands
    they be erased on request. The conflict is sharpest for `dose_calculations`, which exists
    precisely so a past suggestion can be explained years later: erasing it is exactly what
    removes the evidence an investigation would need. Possible resolutions all have costs —
    retain a de-identified subset (but a full `engine_inputs` blob with glucose and carbs is
    hard to de-identify meaningfully), retain under a legal-obligation basis that overrides
    the erasure request, or accept that erasure destroys the audit trail. **The schema
    currently implements the last of those** — a cascade deletes `dose_calculations` with
    everything else, keeping only the pseudonymised `erase_user` audit row. That is a default,
    not a decision.
14. Whether `SELECT` on the base tables should be **revoked** from `insuliscan_app` so that the
    "read through the `current_*` views" rule is enforced by privileges rather than by
    documentation. Currently documented only. It would be real enforcement, but would also
    block legitimate reads of tables that have no view (`users`, `profiles`,
    `parameter_sets`), so it needs an application layer to validate against first.
15. **RESOLVED in migration 0003, with a residual question.** `current_consents` no longer
    prefers either clock. A **withdrawal wins if it is later on either** `decided_at` or
    `received_at`; a **grant counts only if a single grant row is later on both**. Equal
    timestamps resolve to withdrawn. This removes the hole where a phone with a fast clock could
    override a withdrawal the server had already received, and where an offline pair synced in
    reverse order resolved the wrong way.

    The migration also changes `consents.received_at` to default to `clock_timestamp()` instead of
    `now()`: `now()` is transaction time, so a withdrawal and a re-grant arriving in one sync batch
    shared an identical `received_at` and the re-grant could never satisfy "later on both".

    **Residual, for a lawyer rather than an engineer:** the rule is deliberately biased toward
    withdrawal, so a legitimate re-grant can be *delayed* by a skewed clock - the user has
    consented and the system says they have not. For analytics that is the safe error; for
    `health_data_processing`, where withdrawal may stop the app working, it is less obviously so.
    Whether "fail closed" is the right default for every purpose is part of open question 6.

### Meal photographs (added for the CV planning phase — see [cv-plan.md](cv-plan.md) §4)

> **STATUS CHANGE.** Items 16-21 below were hypothetical when written. A photo flow now exists in
> code: `apps/mobile` captures a photograph and `apps/api` forwards it to a hosted vision model.
> **They are therefore live questions, not planning ones.**
>
> What stands in for an answer, until a lawyer gives one:
> - the endpoint refuses to run without `VISION_DEMO_ACK=own-photos-only`, restricting it to the
>   developer's own test meals;
> - EXIF and GPS are stripped twice, on the device before upload and on the server before forwarding;
> - the photograph is never stored, by the app or the server, and only the estimate is logged;
> - a SHA-256 prefix of the stripped bytes **is** logged, which item 11's question about hashes now
>   applies to in practice.
>
> None of that answers item 17, the cross-border transfer question, which the text below calls the one
> that decides whether this approach is viable at all. **No third party's photograph may go through
> this flow until it is answered.**

No photo has been captured or processed. These are the questions to close **before** any is.

16. **Is a meal photograph health data under Art. 9 / Law 09-08 sensitive data in this context?**
    The image is of food, but it is created *in order to compute an insulin dose* and is stored
    against a user who is by definition an insulin user. Our working assumption is that it is
    health data by purpose and inference, and should be treated as such. A lawyer should confirm or
    correct that, because it decides whether photo processing needs the stricter regime.
17. **Does sending a photo to a hosted model constitute a cross-border transfer requiring CNDP
    authorisation**, and does it survive the Law 09-08 restrictions on transfer to countries without
    an adequate level of protection? This is the question that decides on-device versus server, and
    therefore which CV approach is viable at all. A hosted vendor's own terms may separately
    prohibit health-adjacent data.
18. **Incidental personal data in the frame.** A family meal photograph can contain faces,
    bystanders who have consented to nothing, a home interior, and EXIF GPS. We plan to strip EXIF
    at capture. Is that sufficient, or does processing an image that may contain third parties need
    its own basis — and does it change if the photo is never stored?
19. **Is `meal_photo_storage` consent separable in practice from using the app?** Consent must be
    freely given. If the carb estimate requires the photo, declining storage is fine (we discard
    after inference) but declining *processing* means declining the feature. Whether that is a free
    choice, or whether the feature must remain fully optional with manual entry as an equal path, is
    a legal question. (Our design keeps manual entry as the primary path for this reason.)
20. **Training data.** `carb_model_training` consent exists, but using a user's confirmed meals and
    photographs to improve a model is a *different purpose* from delivering their dose. What basis
    is needed, can it be withdrawn retroactively once a model has been trained, and what does
    withdrawal mean for a model whose weights already encode the data? This question has no clean
    technical answer and should be settled before any photo is retained.
21. **Dataset licensing as a compliance question, not just a procurement one.** Nutrition5k's licence
    is stated only as "Creative Commons V4.0" without naming the variant (see cv-plan.md §3), and
    the Moroccan composition tables are paywalled with unknown commercial terms. Using data outside
    its licence in a product is its own exposure, separate from data protection.
