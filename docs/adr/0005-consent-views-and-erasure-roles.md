# ADR 0005 - Legally neutral consents, `current_*` views, and a privileged erasure role

- **Status:** accepted, amended 2026-10-03
- **Date:** 2026-10-02
- **Extends:** [ADR 0004](0004-append-only-and-versioned-parameters.md)

## Context

ADR 0004 established append-only clinical events and immutable versioned parameters. Migration
0001 implemented them and left three gaps that this ADR closes. They look unrelated but share a
root: each is a place where a *convention* was standing in for a *control*.

1. Health data was being stored with no record of what the user had been told or had agreed to.
2. Append-only means a correction is a new row, so "latest glucose" is not the newest row.
   ADR 0004 itself predicted this "will be forgotten at least once" — and nothing stopped it.
3. The erasure escape hatch was a GUC any role could set. It was documented as reserved for the
   erasure procedure, which is a sentence in a file, not an access control.

## Decision

### 1. `consents` records the interaction, not the legal basis

An append-only `consents` table on the same spine as the other event tables: client-generated
UUID, device timestamp, server `received_at`, `correction_of_id`. Columns: `purpose`,
`consent_text_version`, `consent_text_locale`, `granted`.

**The table deliberately does not encode a lawful basis.** No `legal_basis` column, no
"consent required" flag, and — importantly — **no other table requires a granted consent row
before data may be written to it.** It records *what the user was shown and what they answered*
and nothing more.

This is not indecision. We are not qualified to decide whether consent is the lawful basis for
processing health data under Law 09-08 or GDPR Art. 9, and there is a specific reason to suspect
it is the *wrong* basis for the core purpose: consent must be freely withdrawable, and an insulin
app that stops working safely when consent is withdrawn is not offering a free choice. Contract,
vital interests or Art. 9(2)(h) may fit better. By recording only the interaction, **either
answer costs nothing**: if consent is the basis, these rows are the evidence; if it is not, they
are a record of a UX interaction and no migration is needed. Encoding a guess now would have to
be unpicked later, in a table that by design cannot be updated.

Purposes are deliberately per *processing purpose*, because a purpose is the unit at which
consent can be given or withdrawn independently: `health_data_processing`, `meal_photo_storage`,
`carb_model_training`, `analytics`, `clinician_sharing`, `research`,
`marketing_communications`. Whether this is the right granularity is an open question.

**Two mechanisms that are easy to confuse**, so both are documented in the table itself:
`granted = false` is a **new decision** (withdrawal); `correction_of_id` fixes a
**mis-recorded row**. A withdrawal is not a correction of the grant — the grant really happened.

### 2. `current_*` views make the append-only read rule hard to get wrong

One view per correctable table — `current_weight_measurements`, `current_glucose_readings`,
`current_meals`, `current_dose_calculations`, `current_injections`, `current_consents` — each
excluding any row that some other row names as the one it corrects. Chains work for free: with
A corrected by B and B corrected by C, only C survives.

`current_consents` additionally reduces to the latest decision per `(user_id, purpose)`, ordered
by `decided_at DESC, received_at DESC, granted ASC`. The last key means **withdrawal wins an
exact tie** — fail closed. Ordering by the device clock first is a judgment call with a known
weakness, recorded as an open question: a phone offline for a day can upload a grant and a
withdrawal in either order, so `received_at` would give the wrong answer, but `decided_at`
trusts a clock the system already knows it cannot verify (dosing-engine SR-16).

**No view for `parameter_sets`.** "Current" there means the greatest `effective_from <= now()`,
which is a property of *when you ask*, not of the rows. A plain view would look authoritative
and be wrong half the time.

**Enforcement is documentation, for now.** `insuliscan_app` is granted `SELECT` on both the views
and the base tables. Revoking base-table `SELECT` would make the rule a privilege rather than a
convention — the same upgrade this ADR applies to the erasure hatch — but there is no application
layer yet to validate it against, and tables without views (`users`, `profiles`,
`parameter_sets`) would need legitimate exceptions. Recorded as open question 14.

### 3. Erasure requires a role, and audits itself

Two cluster-wide NOLOGIN group roles: `insuliscan_app` (SELECT/INSERT, plus UPDATE on the three
mutable tables) and `insuliscan_erasure` (SELECT/DELETE on `users`, INSERT on `audit_log`).
**`insuliscan_app` is never granted `insuliscan_erasure`, and no grant carries ADMIN OPTION**, so
the application role can neither `SET ROLE` into it nor grant it to itself.

The escape hatch now needs **both** the transaction-scoped `SET LOCAL
insuliscan.allow_erasure = 'on'` **and** `pg_has_role(current_user, 'insuliscan_erasure',
'member')`. Two independent layers result, and the tests show they fail at different places: the
app role is stopped by the privilege system before any trigger runs, while a role that *does*
hold `DELETE` but lacks membership is stopped by the trigger.

A `BEFORE DELETE` trigger on `users` makes the audit row a database guarantee rather than a
promise from whatever script performs the erasure. It also closes a gap in 0001: `users` carries
no append-only trigger, so a user with no clinical rows could previously be deleted by anyone
holding `DELETE`. The audit row's `before`/`after` are **NULL on purpose** — copying the erased
person's data into the audit trail would defeat the erasure it records.

`SECURITY INVOKER`, not `SECURITY DEFINER`: inside a DEFINER function `current_user` is the
function owner, which would both defeat the membership check and log the wrong role. The cost is
that `insuliscan_erasure` needs an explicit `INSERT` grant on `audit_log`.

## Consequences

**Positive**

- Either answer to the lawful-basis question is now cheap, and the question is recorded where
  a lawyer will find it rather than implied by a column name.
- The read-superseded-rows bug is now a thing you have to go out of your way to write.
- The erasure hatch is an access control instead of a convention, with two independent layers,
  and every use leaves a tamper-resistant record naming the role.
- Defence in depth is visible in the tests: they assert *which* layer refuses, so losing one
  silently is a test failure rather than an invisible regression.

**Negative**

- Roles are cluster-wide, not per-database, so the migration creates them only if absent and the
  downgrade deliberately leaves them behind — another database in the same cluster may be using
  them. `downgrade` is therefore not a perfect inverse of `upgrade`.
- `SELECT t.*` in a view is expanded at CREATE time, so adding a column to a base table means
  recreating its view in the same migration. Easy to forget; the drift test does not catch it.
- Two consent mechanisms (`granted = false` versus `correction_of_id`) is one more thing to
  explain, and conflating them would corrupt the consent history in a way that is hard to spot.
- The erasure role's audit grant means a compromised erasure credential can write misleading
  `audit_log` rows. Append-only stops it rewriting history; it does not stop it adding to it.
- Nothing yet prevents application code from reading base tables directly. Until open question
  14 is resolved, the views are a convention again — just a much more convenient one.

## Amendment, 2026-10-03 (migration 0003)

The ordering rule described above - `decided_at DESC, received_at DESC, granted ASC` - trusted the
**device** clock first. That is the one clock the system already knows it cannot verify
(dosing-engine SR-16), and it left a hole: a phone running fast could record a grant that outranked
a withdrawal the server had already received, and an offline grant/withdrawal pair uploaded in
reverse order resolved the wrong way.

Replaced with an asymmetric rule that prefers neither clock:

- a **withdrawal** wins if it is later on **either** axis;
- a **grant** counts only if a **single grant row** is later on **both**.

It must be one row, not maxima taken across rows: two grants, one later on each axis, would
otherwise combine to beat a withdrawal that neither beats alone. Equal timestamps resolve to
withdrawn.

The migration also changes `consents.received_at` from `DEFAULT now()` to
`DEFAULT clock_timestamp()`. `now()` is transaction time, so every row in one sync batch shared an
identical arrival instant - which, under "later on both", made a withdrawal and a re-grant uploaded
together indistinguishable on the server axis and left the re-grant permanently ineffective. This
was found by an existing test failing, not by inspection.

**Cost:** the rule is biased toward withdrawal, so a skewed clock can delay a legitimate re-grant.
For `health_data_processing`, where withdrawal may stop the app functioning, "fail closed" is not
self-evidently right; see open question 15 in data-protection.md.
