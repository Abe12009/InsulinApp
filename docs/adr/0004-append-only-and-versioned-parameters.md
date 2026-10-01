# ADR 0004 - Append-only clinical events and immutable versioned parameters

- **Status:** accepted; extended by [ADR 0005](0005-consent-views-and-erasure-roles.md)
- **Date:** 2026-10-01

> **ADR 0005 acts on two predictions made below.** The "every read must exclude superseded rows"
> cost is now mitigated by `current_*` views, and the erasure escape hatch — described here as
> deliberate but enforced only by convention — now requires membership of a dedicated role and
> audits itself.

## Context

The server stores the history of an insulin user: glucose readings, meals, dose suggestions,
injections. Two questions decide the shape of every table.

**First: what happens when a record is wrong?** A user mistypes 180 as 810, or a CGM back-fills
a corrected value. The obvious answer is `UPDATE`. But a dose was already suggested on the basis
of the wrong number, and possibly injected. If the reading is edited in place, that dose becomes
unexplainable: its stored inputs no longer match any row in the database, and the most important
question anyone can ask afterwards — *why did the app suggest 9 units?* — becomes unanswerable.

**Second: what happens when therapy settings change?** ICR, ISF, target, pen increment and IOB
duration all change over time, and all of them are dose inputs. If a change overwrites the old
values, every dose calculated before the change loses its context.

Both questions have the same shape: history that something else depends on must not be
rewritten.

## Decision

### Clinical events are append-only

`weight_measurements`, `parameter_sets`, `parameter_segments`, `glucose_readings`, `meals`,
`dose_calculations`, `injections` and `audit_log` reject `UPDATE` and `DELETE` through a shared
trigger. **A correction is a new row with `correction_of_id` pointing at the row it supersedes.**

Enforcement is in the database, not the application. An application-layer rule is a rule only
until someone opens a SQL console, writes a migration, or adds a second service.

Consequences that follow directly:

- **Meals are written once, at confirmation.** A draft meal that gets edited three times before
  the user presses confirm would otherwise be three UPDATEs. Drafts therefore stay on the device
  and the row is inserted when the human commits to a number. This also keeps
  `cv_estimated_carbs_g` and `confirmed_carbs_g` as a permanent record of what the model guessed
  versus what the human agreed to.
- **The superseded value stays visible.** That is the point, not a side effect — but see the
  rectification question in [data-protection.md](../data-protection.md) §5, because a
  data-subject rectification request may read differently.
- **Reads must filter.** "Current glucose" is not `SELECT ... ORDER BY measured_at DESC LIMIT 1`;
  it is the latest row that nothing else corrects. Every query over these tables carries that
  burden. This is the real ongoing cost of the decision.

### Three tables are deliberately mutable

`users`, `profiles` and `weight_change_prompts`. Demographics change, and a prompt's response
arrives minutes or days after the prompt. These are not clinical events — no dose is derived
from them — so the append-only cost buys nothing. Their changes belong in `audit_log`.

Keeping this line explicit matters: "everything is immutable" is the kind of rule that gets
quietly broken under delivery pressure, whereas "these seven tables are immutable, these three
are not, and here is why" survives.

### Parameters are versioned and immutable, with no `effective_until`

Changing a parameter creates a new `parameter_sets` row with a new `version` and
`effective_from`. There is no `effective_until`, because closing the superseded row would be an
`UPDATE` — the exact thing being prevented. The set in force at time *T* is the one with the
greatest `effective_from <= T`.

Crucially, **`dose_calculations` records its `parameter_set_id` outright.** The traceability of a
past dose therefore does not depend on that "greatest effective_from" query being correct, which
is good, because such queries are easy to get subtly wrong across timezone boundaries.

**Pen increment, insulin type and the IOB settings live on `parameter_sets`, not on `profiles`.**
They are dose inputs. A dose traced to an ICR and an ISF but not to the pen increment that
rounded it is not fully traced.

### The schedule covers exactly 24 hours

`parameter_segments` carries `day_minutes int4range` over `[0, 1440)`. Overlaps are impossible
(exclusion constraint); gaps are impossible (deferred constraint trigger checking that widths sum
to 1440). A gap would mean a time of day with no ICR — the engine would have nothing to divide by,
and the UI would have to invent a fallback. Making it unrepresentable is cheaper than handling it.

`int4range` of minutes rather than a time range: exact integer arithmetic for the coverage check,
and no DST or time-type gist complications. The cost is that an overnight band such as 22:00–06:00
is two rows.

The coverage check must be **deferred**, or a schedule could not be inserted one segment at a
time inside a transaction — the first INSERT would always fail.

### Erasure is the one explicit hole

Append-only and GDPR Art. 17 conflict. Rather than weakening the trigger, the trigger has a
single documented escape hatch — `SET LOCAL insuliscan.allow_erasure = 'on'` — which lets the
`ON DELETE CASCADE` from `users` run. The named setting means an erasure shows up in any review
as something intentional, and a test asserts the cascade is blocked without it. Details and the
open questions are in [data-protection.md](../data-protection.md) §4.

## Consequences

**Positive**

- A past dose is fully reproducible: its inputs, its engine version, the IOB model and policy,
  and the exact parameter set in force are all recorded and none of them can be rewritten.
- The database, not the application, is the last line of defence. A buggy sync client or an
  ad-hoc SQL session cannot rewrite clinical history.
- An incorrect value and its correction are both retained, so the gap between what the system
  believed and what was true is measurable after the fact.
- Offline-first sync gets easier: with client-generated UUIDs and inserts only, a replayed batch
  is idempotent and there is no update-conflict resolution to design.

**Negative**

- Every read over a clinical table must exclude superseded rows. This is the biggest ongoing
  cost and it will be forgotten at least once.
- Storage grows monotonically. Corrections, recalculations and parameter changes all add rows and
  nothing reclaims them except erasure.
- Erasure needs a deliberate, privileged procedure instead of a plain `DELETE`, and that
  procedure does not reach object storage or backups.
- Three mutable tables mean the rule is "mostly append-only", which must be documented or it
  will be misremembered in both directions.
- A rectification request may not be satisfied by a correcting row; see data-protection.md §5.
