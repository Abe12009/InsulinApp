# IEC 62304 — what it would ask of this repository

> **PROTOTYPE. NOT FOR REAL DOSING.** Synthetic data only.
>
> **This document was written by the developer.** It is a self-assessment by the person who wrote the
> code, which is the least reliable kind. It has not been reviewed by anyone qualified in medical-device
> software processes, and **it is not a compliance claim**. Several clause descriptions below may be
> wrong or out of date — see [§6](#6-facts-that-must-be-verified-against-current-primary-sources).
>
> **No software safety class is asserted.** See [§1](#1-the-safety-class-question-unanswered-on-purpose).

## 1. The safety class question, unanswered on purpose

IEC 62304 assigns a software safety class based on the harm a software failure could cause, and almost
everything the standard then demands scales with that class. So the class is the first question — and it
cannot be answered here.

The class derives from the **risk analysis**. The risk analysis in this repository
([risk-matrix.md](risk-matrix.md)) has **empty severity and probability columns**, by design, because
filling them is a clinical judgement. Naming a class here would therefore mean inventing the answer to a
question nobody qualified has been asked yet, and every process decision downstream would inherit that
invention.

What can be said without inventing anything:

- The software's output is **a number a user acts on by injecting a drug**, and
  [risk-matrix.md](risk-matrix.md) lists several paths by which a software failure could contribute to
  severe hypoglycaemia (H-01, H-05, H-08, H-13, H-15).
- The standard's lowest class is for software whose failure cannot contribute to a hazardous situation,
  or where the resulting harm is not serious injury. **Whether the risk controls outside the software —
  a human reading, confirming and manually dialling every dose — are sufficient to place it there is
  precisely the question for a consultant**, and I am not going to guess at it.
- A consultant should also confirm whether the class can be assigned per **software item** rather than to
  the whole system, which would matter here: the dosing engine
  ([ADR 0002](../adr/0002-on-device-dosing-engine.md)) is deliberately isolated from the UI, the storage
  layer and (in Variant B) any model.

**Everything in §2 to §5 is therefore written as "here is the evidence that exists", not as "here is
what the applicable class requires".**

## 2. Status summary

| Clause area | Status | One-line reason |
|---|---|---|
| Software development plan | ❌ missing | No plan document exists. ADRs record decisions, not process. |
| Requirements specification | 🟡 partial | 17 safety rules specified and traced; no requirements document, and nothing covering non-safety requirements. |
| Architectural design | 🟡 partial | ADRs 0001–0005 cover the significant decisions; no architecture document, no interface specifications. |
| Detailed design | ❌ missing | Code and docstrings only. |
| Unit implementation and verification | ✅ strong | 130 engine tests, 100 % branch coverage enforced in CI, property tests, an independent differential implementation, mutation checks. |
| Integration and integration testing | 🟡 partial | 7 mobile suites and 165 schema tests exist; no integration test plan, no defined integration strategy. |
| System testing | ❌ missing | No system-level test plan, no requirements-to-system-test coverage record. |
| Release | ❌ missing | Every package is version `0.0.0`. No release records, no residual-anomaly list. |
| Risk management (clause 7) | ❌ missing | Blocked on severity and probability in [risk-matrix.md](risk-matrix.md). |
| Configuration management (clause 8) | 🟡 partial | Git, pinned dependencies, append-only versioned parameter sets; no SOUP control, no formal change records. |
| Problem resolution (clause 9) | ❌ missing | No defect log. Bugs found during development exist only in commit messages. |
| Maintenance (clause 6) | ❌ missing | No maintenance plan; nothing is deployed. |

## 3. Requirements and traceability

**What exists, and it is the strongest part of this repository.**

[docs/traceability.md](../traceability.md) holds 17 safety rules (`SR-1` … `SR-17b`, with lettered
sub-rules) each mapped to the literal tests that prove it, written so every row is runnable:

```bash
cd packages/dosing-engine && npx vitest run -t "69 mg/dL locks out"
```

Verification evidence behind those rows:

- 130 tests in `test/calculate.test.ts` (table-driven, `R*`) and `test/properties.test.ts` (fast-check
  property tests, `P*`).
- **100 % branch coverage enforced by CI** via thresholds in `vitest.config.ts` — the build fails below
  it, so coverage cannot silently rot.
- An **independent implementation** in `packages/dosing-engine/differential/`, transcribed from the
  package README rather than from the TypeScript, compared across 5,125 cases on outcome kind, reason
  code, dose and every breakdown field to within 1e-12.
- That harness is itself **mutation-tested**, so a green run means something: changing the reference's
  soft cap from 15 to 16 U produces 10 disagreements; flipping tie-rounding produces 9.

**What is missing:**

- **No requirements document.** `SR-*` identifiers specify *safety* behaviour. There is no specification
  of anything else the software does — screens, storage, error handling, performance — so there is no
  set of requirements for a system test plan to trace to.
- **No requirements for the mobile layer or the schema.** Both are well tested; neither has stated
  requirements its tests can be traced *from*. The tests are the specification, which is backwards for
  this purpose.
- **No upward trace to the risk analysis.** The `SR-*` rules exist, and the hazards exist, and
  [risk-matrix.md](risk-matrix.md) links hazards to tests — but there is no record that the set of risk
  controls is *complete* with respect to the hazards, which is the direction the standard cares about.
- **No distinction between a requirement and a design choice.** `SR-9` ("ties round down") is a design
  decision recorded as a safety rule; whether it should be a requirement is a clinical question.
- **The differential harness's known limitation**, recorded in its own documentation: the same author
  wrote the README and the TypeScript, so it is a second expression of one understanding, not an
  independent one. It catches transcription slips, not shared misconceptions. **Independent review by
  someone who did not write this code has never happened.**

## 4. SOUP (software of unknown provenance)

Taken from the manifests as they stand. Versions below must match
`package.json`, `apps/mobile/package.json`, `packages/dosing-engine/package.json`,
`apps/api/pyproject.toml` and `tools/cv-eval/pyproject.toml`; a mismatch means this table has rotted.

**The split below is mine and should be checked.** I have divided components by whether they reach a
patient's device, because that seems to be what determines how much the standard cares — but *whether
build and test tooling counts as SOUP* is a question for a consultant, and the answer changes the size
of this table considerably.

### 4a. Runtime, ships to the patient's device

| Component | Version | Purpose |
|---|---|---|
| `expo` | `~57.0.26` | Application runtime and build toolchain |
| `react` | `19.3.0` | UI component model |
| `react-native` | `0.86.3` | Native UI bridge (pinned by a root `overrides` entry) |
| `expo-sqlite` | `~57.0.3` | On-device clinical record storage |
| `expo-status-bar` | `~3.0.8` | Status bar appearance |
| `@react-native-community/slider` | `5.2.0` | Input control |
| `@insuliscan/dosing-engine` | workspace | **First-party, not SOUP.** Listed so the boundary is explicit |

### 4b. Backend runtime

| Component | Version | Purpose |
|---|---|---|
| PostgreSQL | 17 | Clinical record database; enforces append-only and schedule-coverage constraints |
| `sqlalchemy` | `>=2.0.36` | Schema definition |
| `alembic` | `>=1.14` | Migrations |
| `psycopg[binary]` | `>=3.2` | Database driver |

### 4c. Build and test tooling only

| Component | Version | Purpose |
|---|---|---|
| `vitest` | `^5.0.3` | Engine test runner; enforces the coverage gate |
| `@vitest/coverage-v8` | `^5.0.3` | Coverage measurement |
| `fast-check` | `^3.23.2` | Property-based testing |
| `typescript` | `^5.7.2` | Type checking |
| `jest` | `^30.0.0` | Mobile test runner |
| `jest-expo` | `~57.0.5` | Expo preset for Jest |
| `@testing-library/react-native` | `^14.0.1` | Component testing |
| `eslint` | `^9.0.0` | Linting, enforced in CI |
| `eslint-config-expo` | `~57.0.2` | Lint rule set |
| `@types/jest` | `^30.0.0` | Type declarations |
| `@types/react` | `~19.3.0` | Type declarations |
| `pytest` | `>=8.3` | Schema and harness tests |
| `hatchling` | — | Python build backend |
| Node.js | 22 | Required: the mobile storage tests use `node:sqlite` |
| Python | `>=3.12` | Differential reference and both Python projects |

`tools/cv-eval` is **deliberately standard-library only** — "a metric nobody can audit because it is
buried in a dependency is not much use in a safety argument". That is the one place in this repository
where the SOUP burden was pre-empted by design rather than inherited.

### 4d. What the standard wants per SOUP item, and what is missing

For every component above, **all of the following are missing**:

- A stated functional and performance requirement for *why* this component is used and what is relied on.
- Required hardware and software to support it.
- A **documented review of published anomaly lists** for the version in use, and an assessment of whether
  any known anomaly affects a risk control. Nothing of this kind has been done for any component.
- A pinning and upgrade policy. Current state is mixed: `react-native` is pinned exactly with a root
  `overrides`, most JS is caret-ranged, Python is floor-ranged (`>=`), and only
  `package-lock.json` fixes the resolved tree. **Caret and floor ranges mean the tested configuration and
  a future installed configuration can differ**, which for a risk-control-bearing component is a real
  gap, not a formality.
- A plan for abandonment or a breaking upstream change.
- Whether any SOUP sits in the path of a risk control. One case is already known and is *not* yet
  assessed: `expo-sqlite` stores the injection log from which insulin-on-board is computed (H-13), so a
  storage fault has a dose consequence.
- One deliberate asymmetry worth recording: the mobile tests run against **`node:sqlite`**, not
  `expo-sqlite`. That was chosen to get real SQL and real triggers under test, but it means the component
  that ships is **not the component that is tested**. A consultant should say whether that is acceptable.

## 5. Change control, configuration management, problem resolution

### What exists

- **Version control** with the full history; every change is attributable to a commit.
- **Architecture Decision Records** [0001](../adr/0001-stack-and-monorepo.md) …
  [0005](../adr/0005-consent-views-and-erasure-roles.md) recording the significant decisions and their
  reasoning.
- **CI gates** that fail the build on: type errors, lint errors, a drop below 100 % engine branch
  coverage, differential disagreement, any mobile or schema test failure, and an invalid bundled
  ground-truth example.
- **Append-only clinical data** with a deliberate, doubly-locked escape hatch (migration 0002), so the
  record of what was advised cannot quietly change.
- **Versioned parameter sets**, never edited in place, with a database-enforced 24-hour coverage
  constraint — effectively change control over the clinical parameters themselves.
- A `compare_metadata` drift test that fails when the schema and the migrations disagree.

### What is missing

- **No defect or anomaly log.** Several real bugs were found during development — a collapsed two-step
  confirmation that jumped straight to the injection screen, a three-valued-logic flaw that silently
  opened the erasure gate, a `now()`-versus-`clock_timestamp()` ordering fault, a wrong rounding claim in
  the engine README — and every one of them exists only in a commit message. There is no record of
  which were found by which activity, which remain open, or which were assessed for risk impact.
- **No impact analysis on change.** Nothing records which requirements, risk controls or tests a change
  touches. The CI suite is the only check, which is substantial but is not an analysis.
- **No review step.** Every line in this repository was written and approved by the same person. There
  are no pull requests, no reviewers, no sign-offs. For a risk-control-bearing change that is the most
  significant process gap in this section, and no amount of test coverage substitutes for it.
- **No release process.** Every package is `0.0.0`. No versioning scheme, no release notes, no record of
  which code was verified for which release, no residual-anomaly list accompanying a release.
- **No configuration record of the verified environment.** Node 22 is a hard requirement for the storage
  tests and PostgreSQL 17 for the schema tests; both are in CI configuration rather than in a controlled
  statement of the verified configuration.
- **No maintenance plan**, and no mechanism for feeding field problems back in — which also blocks the
  probability column in [risk-matrix.md](risk-matrix.md), since probability estimates need field data.

## 6. Facts that must be verified against current primary sources

Items marked ⚠ are where my confidence is lowest.

1. ⚠ The **current edition of IEC 62304** and its amendment status. My description of the clause
   structure and of what each clause requires may be out of date or wrong in detail; treat §2 as a
   checklist to re-derive from the standard, not as the standard.
2. The exact criteria distinguishing the safety classes, and whether **external risk controls** (a human
   confirming and manually dialling every dose) can reduce the class.
3. Whether the class may be assigned **per software item** or only to the system as a whole.
4. Whether **build and test tooling counts as SOUP**, which decides whether §4c is in scope at all.
5. What a SOUP **anomaly-list review** must actually consist of, and what evidence it leaves behind.
6. ⚠ Whether **IEC 82304-1** (health software products) applies in addition, and what it adds for a
   consumer-facing application.
7. Whether **IEC 62366-1** usability engineering is mandatory for the chosen class and market, and what
   its minimum evidence is — this repository has no usability evidence of any kind.
8. Whether a **quality management system** (ISO 13485) must be in place before, or alongside, these
   lifecycle processes.
9. ⚠ Whether legacy-software or "software previously developed without 62304" provisions could apply
   to work done in this repository before any process existed, or whether it must be re-developed.
10. Whether the testing-against-`node:sqlite`-while-shipping-`expo-sqlite` asymmetry (§4d) is acceptable,
    and if not, what is required instead.
11. Whether this repository's commit history can serve as configuration-management evidence, or whether
    specific records are required that git does not provide.
