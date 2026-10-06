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
| Requirements specification | 🟡 partial | 18 safety rules (55 traced rows including sub-rules); no requirements document, and nothing covering non-safety requirements. |
| Architectural design | 🟡 partial | ADRs 0001–0005 cover the significant decisions; no architecture document, no interface specifications. |
| Detailed design | ❌ missing | Code and docstrings only. |
| Unit implementation and verification | ✅ strong | 145 engine tests, 100 % branch coverage enforced in CI, property tests, an independent differential implementation, mutation checks. |
| Integration and integration testing | 🟡 partial | 8 mobile suites (140 tests) and 165 schema tests exist; no integration test plan, no defined integration strategy. |
| System testing | ❌ missing | No system-level test plan, no requirements-to-system-test coverage record. |
| Release | ❌ missing | Every package is version `0.0.0`. No release records, no residual-anomaly list. |
| Risk management (clause 7) | ❌ missing | Blocked on severity and probability in [risk-matrix.md](risk-matrix.md). |
| Configuration management (clause 8) | 🟡 partial | Git, pinned dependencies, append-only versioned parameter sets; no SOUP control, no formal change records. |
| Problem resolution (clause 9) | ❌ missing | No defect log. Bugs found during development exist only in commit messages. |
| Maintenance (clause 6) | ❌ missing | No maintenance plan; nothing is deployed. |

## 3. Requirements and traceability

**What exists, and it is the strongest part of this repository.**

[docs/traceability.md](../traceability.md) holds 18 safety rules (`SR-1` … `SR-18`, 55 rows with the
lettered sub-rules) each mapped to the literal tests that prove it, written so every row is runnable:

```bash
cd packages/dosing-engine && npx vitest run -t "69 mg/dL locks out"
```

Verification evidence behind those rows:

- 145 tests in `test/calculate.test.ts` (table-driven, `R*`) and `test/properties.test.ts` (fast-check
  property tests, `P*`).
- **100 % branch coverage enforced by CI** via thresholds in `vitest.config.ts` — the build fails below
  it, so coverage cannot silently rot.
- An **independent implementation** in `packages/dosing-engine/differential/`, transcribed from the
  package README rather than from the TypeScript, compared across 5,141 cases on outcome kind, reason
  code, dose and every breakdown field to within 1e-12, covering both IOB policies.
- That harness is itself **mutation-tested**, so a green run means something: changing the reference's
  soft cap from 15 to 16 U produces 10 disagreements; flipping tie-rounding produces 9; and in the
  `'reduce-total'` branch, clamping the correction instead of the total produces 2188, dropping the
  signed correction below target produces 273, and omitting the floor field produces 431.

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

**Every version below is the LOCKED version** — read from `package-lock.json`, `apps/api/uv.lock`
and `tools/cv-eval/uv.lock`, not from the declared ranges. That distinction mattered: this table
previously cited ranges, and three of them had already drifted from what was installed
(`typescript ^5.7.2` → **5.9.3**, `eslint ^9.0.0` → **9.39.5**, `pytest>=8.3` → **9.1.1**).

Direct JS dependencies are now **pinned exactly** in `apps/mobile/package.json` and
`packages/dosing-engine/package.json`, so the manifest states fact rather than intent, and CI
installs with `npm ci` / `uv sync --frozen` so a stale lock fails the build. Python `pyproject.toml`
floors stay `>=` — pinning `==` there would make the project unresolvable — with the lock doing the
pinning.

**The split below is mine and should be checked.** I have divided components by whether they reach a
patient's device, because that seems to be what determines how much the standard cares — but *whether
build and test tooling counts as SOUP* is a question for a consultant, and the answer changes the size
of this table considerably.

### 4a. Runtime, ships to the patient's device

| Component | Version | Purpose |
|---|---|---|
| `expo` | `57.0.26` | Application runtime and build toolchain |
| `react` | `19.3.0` | UI component model |
| `react-native` | `0.86.3` | Native UI bridge (pinned by a root `overrides` entry) |
| `expo-sqlite` | `57.0.3` | On-device clinical record storage |
| `expo-image-picker` | `17.0.11` | Camera capture and permissions |
| `expo-image-manipulator` | `14.0.8` | On-device re-encode, which is what strips EXIF/GPS |
| `expo-constants` | `57.0.20` | Reads `apiBaseUrl` from app config |
| `expo-status-bar` | `3.0.9` | Status bar appearance (declared `~3.0.8`; the lock resolved 3.0.9) |
| `@react-native-community/slider` | `5.2.0` | Input control |
| `@insuliscan/dosing-engine` | workspace | **First-party, not SOUP.** Listed so the boundary is explicit |

### 4b. Backend runtime

| Component | Version | Purpose |
|---|---|---|
| PostgreSQL | 17 | Clinical record database; enforces append-only and schedule-coverage constraints |
| `sqlalchemy` | `2.1.1` | Schema definition (floor `>=2.0.36`) |
| `alembic` | `1.20.0` | Migrations (floor `>=1.14`) |
| `psycopg[binary]` | `3.3.6` | Database driver (floor `>=3.2`) |
| `fastapi` | `0.142.2` | **The repo's first web framework.** Chosen for pydantic: strict validation of a third-party model's output is a safety boundary, and declaring it beats hand-rolled checks |
| `starlette` | `1.7.0` | ASGI layer under FastAPI |
| `pydantic` | `2.13.5` | The vision contract. Load-bearing for safety, not convenience |
| `uvicorn` | `0.54.0` | ASGI server |
| `httpx` | `0.28.1` | Outbound vision call, and FastAPI's TestClient |
| `python-multipart` | `0.0.32` | Parses the photo upload |

### 4c. Build and test tooling only

| Component | Version | Purpose |
|---|---|---|
| `vitest` | `5.0.3` | Engine test runner; enforces the coverage gate |
| `@vitest/coverage-v8` | `5.0.3` | Coverage measurement |
| `fast-check` | `3.23.2` | Property-based testing |
| `typescript` | `5.9.3` | Type checking (declared `^5.7.2` until this pass; the range had drifted) |
| `jest` | `30.5.2` (plus **29.7.0** transitively) | Mobile test runner — see the finding below |
| `jest-expo` | `57.0.5` | Expo preset for Jest |
| `@testing-library/react-native` | `14.0.1` | Component testing |
| `eslint` | `9.39.5` | Linting, enforced in CI (declared `^9.0.0` until this pass) |
| `eslint-config-expo` | `57.0.2` | Lint rule set |
| `@types/jest` | `30.0.0` | Type declarations |
| `@types/react` | `19.3.0` | Type declarations |
| `pytest` | `9.1.1` | Schema and harness tests (floor `>=8.3`; the lock pins 9.1.1) |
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
- ~~A pinning and upgrade policy.~~ **Closed this pass.** Direct JS dependencies are pinned exactly,
  CI installs with `npm ci` and `uv sync --frozen`, and all three lockfiles are tracked. The tested
  configuration and the installed configuration can no longer differ silently. What is still missing is
  the *upgrade* half: no policy says who reviews a bump, or how often one is due.
- A plan for abandonment or a breaking upstream change.
- Whether any SOUP sits in the path of a risk control. One case is already known and is *not* yet
  assessed: `expo-sqlite` stores the injection log from which insulin-on-board is computed (H-13), so a
  storage fault has a dose consequence.
- **Two majors of the test runner in one tree.** `jest` resolves to both **30.5.2** (direct) and
  **29.7.0** (transitive, via the Expo tooling). Pinning the direct dependency does not fix it. Harmless
  as far as anything here shows, but it is exactly the kind of thing a SOUP review is supposed to
  surface rather than discover later.
- **67 advisories across the dependency tree** (60 high, 7 moderate), fanning out from **three** root
  causes: `braces`, `node-forge` and `uuid`, all reached through the Expo build toolchain rather than
  through anything that ships. Pre-existing and not introduced by the pinning — `package-lock.json` is
  unchanged by it — but newly *visible*, because `npm ci` and `npm audit` were run deliberately. **No
  remediation has been attempted**: `npm audit fix --force` would move Expo off its pinned versions.
  This is the concrete evidence that the missing anomaly-list review above is a real gap, not a
  formality.
- **`npx expo-doctor` fails two of its 21 checks**, both pre-existing (the lockfile is unchanged by this
  pass, so the installed tree is the same one it would have reported on before):
  - Four major-version mismatches against what Expo SDK 57 expects: `jest` (wants `~29.7.0`, has
    `30.5.2`), `@types/jest`, `typescript` (wants `~6.0.3`, has `5.9.3`) and `expo-status-bar` (an
    upstream renumbering). **The `jest` mismatch is the direct cause of the duplicate-major finding
    above** — Expo's tooling pulls the 29.x it expects alongside the declared 30.x.
  - `app.json` carries `newArchEnabled`, which the current config schema rejects.
  Neither was remediated here: aligning them is a dependency-upgrade decision with its own
  verification, and removing an app-config flag can change runtime behaviour. Recorded so the next
  person inherits the finding rather than rediscovering it.
- The asymmetry between the tested and shipped SQLite driver is **narrowed but not closed** — see §4e.

### 4e. The shipped SQLite driver is still not the tested one

The mobile tests run `node:sqlite`; the app ships `expo-sqlite`, which sits in the path of the
insulin-on-board calculation (risk-matrix H-13). Three findings, each from trying it rather than
assuming:

1. Under `jest-expo`, `expo-sqlite`'s JS layer imports cleanly and then `openDatabaseAsync` throws
   `TypeError: _ExpoSQLite.default.NativeDatabase is not a constructor` — jest-expo stubs the native
   module, so no SQL executes.
2. **The package ships a Node build that is an explicit no-op.** `web/SQLiteModule.node.ts` says so in
   its first line, and its `execAsync` is an empty function. A test routed through it would be **green
   against a database that executed nothing** — a worse outcome than no test, and the obvious thing for
   the next person to reach for.
3. The real web path needs `window`, a Worker and wa-sqlite wasm, and is a different SQLite build from
   the one on iOS/Android, so it would be partial parity at best.

**What was done instead:** `apps/mobile/tests/parityScenario.ts` holds the write → correction →
IOB-read path as a framework-free function returning facts rather than assertions, so one scenario can
be pointed at either driver. `tests/storageParity.test.ts` runs it against `node:sqlite` in CI (22
checks). The `expo-sqlite` half is a **documented manual pre-release gate** — the procedure is in
`apps/mobile/README.md` under "Storage parity".

**Still open:** nobody has run the scenario against `expo-sqlite` yet, so its outcome is unknown.
Closing this needs a device or emulator runner (Detox or Maestro plus an EAS build). A consultant
should say whether a manual gate is acceptable for a component in the path of a risk control.

## 5. Change control, configuration management, problem resolution

### What exists

- **Version control** with the full history; every change is attributable to a commit.
- **Architecture Decision Records** [0001](../adr/0001-stack-and-monorepo.md) …
  [0005](../adr/0005-consent-views-and-erasure-roles.md) recording the significant decisions and their
  reasoning.
- **CI gates** that fail the build on: type errors, lint errors, a drop below 100 % engine branch
  coverage, differential disagreement, any mobile or schema test failure, and an invalid bundled
  ground-truth example.
- **Reproducible installs**: `npm ci` and `uv sync --frozen`, so CI installs exactly the locked tree and
  a lock that disagrees with a manifest fails the build rather than being quietly updated.
- **Append-only clinical data** with a deliberate, doubly-locked escape hatch (migration 0002), so the
  record of what was advised cannot quietly change.
- **Versioned parameter sets**, never edited in place, with a database-enforced 24-hour coverage
  constraint — effectively change control over the clinical parameters themselves.
- A `compare_metadata` drift test that fails when the schema and the migrations disagree.

### What is missing

- **The vision path has still never been executed against a real model.** `tools/cv-eval/cv_eval/smoke/`
  now exists to do exactly that and has been proven end to end against a fake transport (59 tests), but
  the real run is gated on an operator passing `--i-have-the-key-set`. Until that happens, every claim
  in this repository about the vision path - latency, validation-failure rate, whether a real model
  returns anything the contract accepts - is a claim about a fake. The smoke runner is the instrument
  for closing that gap, not the evidence that it is closed.
- **No defect or anomaly log.** The first field-reported defect has now happened and has nowhere to
  live except a commit message: `crypto.getRandomValues` in `apps/mobile/src/ids.ts` crashed on a
  physical phone at the first database write while all 140 tests passed, because the Jest environment
  (Node) provides a global the shipping runtime (Hermes) does not. It is fixed, with a regression test
  and a lint rule, but there is still no record anyone could audit: no defect id, no severity, no link
  from the defect to the risk analysis, no statement of which other hazards the same class could reach.
  That record is what clause 9 asks for and it does not exist.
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
