# Hazard analysis — ISO 14971-style, severity and probability unfilled

> **PROTOTYPE. NOT FOR REAL DOSING.** Synthetic data only.
>
> **This document was written by the developer.** It has not been reviewed by a clinician or by anyone
> qualified in risk management, and it is **not a risk management file**. It is the engineering input to
> one: the hazards a developer can see, and what the code currently does about each.
>
> **Severity and probability are deliberately empty and no engineer may fill them.** They are clinical
> and epidemiological judgements. A plausible-looking number in those columns would make this document
> worse than useless, because everything downstream — risk acceptability, the software safety
> classification in [software-lifecycle.md](software-lifecycle.md), the order of work in
> [gaps.md](gaps.md) — depends on them being right.

## How to read the columns

| Column | What it holds | Who fills it |
|---|---|---|
| Hazard | The potential source of harm | engineer (drafted here) |
| Hazardous situation | The circumstance in which a person is exposed to it | engineer (drafted here) |
| Harm | The clinical outcome | engineer drafts, **clinician corrects** |
| **Severity** | **EMPTY** | clinician |
| **Probability** | **EMPTY** | clinician + post-market data |
| Existing control | What in this repository reduces it, with a runnable citation | engineer |
| Residual risk | **What remains unprotected, as a statement of fact — not a rating** | engineer drafts, clinician rates |
| Owner | Who holds the open work | — |

### Why "residual risk" is prose and not a score here

A residual risk *rating* is a function of severity and probability. Those columns are empty, so any
rating in this document would be invented — which is the one thing the brief forbids. What the column
holds instead is a verifiable factual statement of what is still exposed after the listed control. A
clinician can then rate it. Describing the hole is engineering; scoring it is not.

### How to verify a citation

Every engine citation is a traceability ID from [traceability.md](../traceability.md) plus the literal
test name, so each is runnable:

```bash
cd packages/dosing-engine && npx vitest run -t "69 mg/dL locks out"
cd apps/mobile           && npx jest -t "hard confirmation is two deliberate steps"
```

**One trap, found by running every citation in this document rather than reading them.** Both runners
treat `-t` as a **regular expression**, so a test name containing parentheses silently matches nothing
and reports `130 skipped` — which looks like a missing test rather than a bad filter:

```bash
npx vitest run -t "refuses carbs 600 (a decimal slip)"    # 130 skipped - NOT a missing test
npx vitest run -t "refuses carbs 600 \(a decimal slip\)"  # 1 passed
```

Several names in [traceability.md](../traceability.md) contain parentheses, and its copy-paste recipe
does not mention this. Anyone auditing these citations should escape the parentheses before concluding a
control does not exist.

Where a control is a documented assumption rather than a test, the citation points at the engine
README's [assumptions list](../../packages/dosing-engine/README.md#assumptions-a-clinician-must-review)
and says so. **Where there is no control, the cell says NONE in bold.** Those rows are the point of the
document.

---

## A. Carbohydrate input

| ID | Hazard | Hazardous situation | Harm | Sev | Prob | Existing control | Residual risk (not a rating) | Owner |
|---|---|---|---|---|---|---|---|---|
| H-01 | Carbohydrate quantity entered far above the true value (decimal slip) | User types 600 for 60 g, or 450 for 45 g, and accepts the resulting dose | Insulin overdose → severe hypoglycaemia, seizure, death | | | Engine refuses >400 g with a **distinct** reason code so the slip can be named: `SR-4a1`, `R4 > refuses carbs 600 (a decimal slip)`, `refuses carbs 401`. UI echo: `apps/mobile/tests/flow.test.tsx` → `the decimal-slip echo`. Extra confirmation above 150 g: `LARGE_MEAL_CARBS_G` in `apps/mobile/src/thresholds.ts`, `the large-meal gate` | **A slip inside the ceiling is not caught by the engine at all** — 30 typed as 300 is a valid input. The only guard is the UI type-it-back echo, whose effectiveness is unmeasured (no usability testing). The 150 g threshold is an engineering guess, flagged for review in its own docstring | clinician (threshold), engineering (echo evidence) |
| H-02 | CV carbohydrate estimate materially wrong, user confirms it anyway (**Variant B only**) | Automation bias: user taps confirm without checking, or cannot tell a wrong estimate from a right one | Over- or under-dose depending on error direction | | | Engine refuses carbohydrates not marked human-confirmed: `SR-3`, `R3 > refuses unconfirmed carbs`. Design intent in [cv-plan.md §2](../cv-plan.md) (anti-rubber-stamp UI, abstention path). Measurement apparatus exists: [tools/cv-eval](../../tools/cv-eval/README.md) | **No model exists, so there is nothing to point at as an implementation.** The confirmation gate makes confirmation *mandatory*, not *meaningful* — a habitual tap satisfies it. Whether the proposed anti-rubber-stamp measures work is an empirical question about people and **no human-factors study has been done**. No acceptance threshold for estimate accuracy has been set; the report prints that table empty | clinician + usability (threshold and evidence) |
| H-03 | Hidden carbohydrate absent from an estimate (**Variant B only**) | Oil, sugar in tea, flour thickening a soup — invisible in a photograph | Under-dose → hyperglycaemia; repeated, contributes to long-term harm | | | Known and documented in [cv-plan.md](../cv-plan.md) §"Known hard cases"; the ground-truth protocol logs oil and sugar as weighed components ([collection protocol](../../tools/cv-eval/docs/collection-protocol.md)); the per-dish register carries a `hidden_carb_risk` column. **Now also a product control**: the review screen names oil, drink sugar, thickened sauce, fillings and depth as explicit prompts and states that the real figure is HIGHER than the picture suggests — `apps/mobile/tests/review.test.tsx` → `rule 5: what a photo cannot see` | **Prompts are not a measurement.** Whether naming blind spots changes what a user enters is unmeasured; no usability testing has been done. The dish list and its risk ratings remain an engineer's draft awaiting a dietitian | dietitian + usability |
| H-04 | Carbohydrate value carried over from a previous meal | User returns to a stale screen and the old figure is still present | Dose computed for the wrong meal | | | `apps/mobile/tests/navigation.test.tsx` → `going back never leaves a stale result on screen`; `an abandoned draft expires` | Draft expiry duration is an engineering choice, not reviewed | clinician |

## B. Glucose input and timing

| ID | Hazard | Hazardous situation | Harm | Sev | Prob | Existing control | Residual risk (not a rating) | Owner |
|---|---|---|---|---|---|---|---|---|
| H-05 | Correction calculated from an out-of-date glucose reading | Reading taken 40 min ago; glucose has since fallen | Over-correction → hypoglycaemia | | | Engine refuses readings older than 15 min: `SR-2`, `R2 > 15:01 old is refused`, `R2 > 60:00 old is refused`; boundary pinned by `SR-2a`. Mobile mirrors the same boundary: `apps/mobile/tests/clock.test.ts` → `readingIsStale matches the engine boundary` | **The 15-minute limit is an engineering guess** (engine assumption 4) and assumes single fingerstick readings. A reading 14 minutes old during a rapid fall is accepted with no trend information at all | clinician |
| H-06 | Device clock wrong, making an old reading appear fresh | Phone clock running slow, or moved backwards between sessions | Correction from stale data → hypoglycaemia | | | Engine has no clock; staleness derives purely from caller-supplied `now`: `SR-16`, `R13 > reading age depends only on the supplied now`. Fast clock fails safe: `SR-16a`. Mobile takes elapsed time from two clocks and believes the **larger**: `apps/mobile/tests/elapsed.test.tsx` → `elapsedMsSince takes the larger of the two clocks`, `a reading is judged by whichever clock says more time passed`, `a clock that has moved invalidates the reading` | **A wall clock moved backwards between sessions remains undetectable, and is pinned as current behaviour rather than accepted behaviour** (`SR-16b`, engine assumption 13). No clock on the device is authenticated; there is no trusted time source | engineering + clinician (is the two-clock narrowing sufficient?) |
| H-07 | Glucose reading entered in the wrong unit | User in an mmol/L market enters 7.8 as 78, or a meter displays mmol/L | 78 mg/dL reads as a near-hypo → suppressed correction, or lockout at a normal glucose; the reverse direction is worse | | | Implausible values outside 20–600 refused: `SR-4b`, `R4 > refuses glucose 19 (below 20)`, `refuses glucose 601 (above 600)` | **NONE for unit confusion itself.** The application is mg/dL only with no unit guard (engine assumption 15), and plausible-but-wrong conversions sit inside the accepted range. Named in [intended-use.md](intended-use.md) as the most alarming gap in the current build for an international product | clinician + regulatory (exclude the market, or build mmol/L properly) |
| H-08 | Glucose below the hypo threshold yet a dose is still suggested | User is at 65 mg/dL and about to eat | Insulin on top of an existing hypo → severe hypoglycaemia | | | Engine returns `LOCKOUT` with no dose field at all: `SR-1`, `R1 > 69 mg/dL locks out`; `SR-1a`, `R1 > returns the hypo protocol and no dose field at all`. Gate order proven: a stale low still locks out (`SR-1b`), an implausible low is refused rather than treated as a hypo (`SR-1c`). Property: `P5 LOCKOUT and REFUSED never carry a dose`. UI cannot render a number: `apps/mobile/tests/variants.test.tsx` → `LOCKOUT and REFUSED never render a dose number`, `lockout` | **The 70 mg/dL threshold and the rule-of-15 protocol are engineering placeholders** (engine assumptions 2 and 3), not individualised by weight, by insulin on board, or by how far below 70 the reading is | clinician |

## C. Dose arithmetic and delivery

| ID | Hazard | Hazardous situation | Harm | Sev | Prob | Existing control | Residual risk (not a rating) | Owner |
|---|---|---|---|---|---|---|---|---|
| H-09 | Large dose presented as routine | Computed dose of 30 U shown like any other suggestion and accepted | Large insulin overdose | | | Doses above 15 U return `REQUIRES_HARD_CONFIRMATION`: `SR-10`, `R9 > 15.5 U needs hard confirmation`, `30 U needs hard confirmation`. Two deliberate UI steps: `apps/mobile/tests/flow.test.tsx` → `hard confirmation is two deliberate steps` | **The 15 U cap is an engineering guess, not weight-based or TDD-based** (engine assumption 5): a 20 kg child and a 100 kg adult get the same cap. It is a *soft* cap — confirmation, not refusal | clinician |
| H-10 | Soft cap evaded by rounding | A 15.04 U dose rounds to 15.0 and slips past a cap checked after rounding | Large dose presented as routine | | | Cap is evaluated on the **unrounded** dose: `SR-10a`, `R9 > 15.04 U unrounded needs confirmation even though it rounds to 15.0`, `reports the unrounded value that tripped the cap`. Boundary both ways: `SR-10b`. Property: `P3 a plain RECOMMENDATION never exceeds the soft cap, rounded or unrounded` | None identified beyond the cap value itself (H-09) | — |
| H-11 | Dose not deliverable on the user's pen, or dialled wrongly | Suggestion of 4.25 U on a 1 U pen; or the user misreads the number while dialling | Wrong quantity delivered | | | Pen increment restricted to 0.5 or 1.0 and anything else refused: `SR-4g`, `R4 > refuses pen increment 2`, `refuses pen increment 0.1`. Dose always an exact multiple: `SR-9b`, `P4 a dose is always an exact multiple of the pen increment`. Injection screen does not prefill and requires both numbers: `apps/mobile/tests/injectionLog.test.tsx` → `nothing is ever prefilled`, `the injection screen does not lead the user` | **Pen dead zone unhandled**: a computed 0.25 U silently becomes 0 U with no explanation beyond the breakdown (engine assumption 14). Whether the no-prefill design actually reduces mis-dialling is unmeasured | clinician (dead zone), usability (no-prefill evidence) |
| H-12 | Rounding in the unsafe direction | Ties rounded up, systematically over-dosing by half an increment | Cumulative over-delivery | | | Exact ties round **down**: `SR-9`, `R8 > rounds 4.25 at a 0.5 increment to 4`, `rounds 4.5 at a 1 increment to 4`, plus the full `R8 rounding` table. Applied end to end, not just in the helper: `SR-9a`. Rounding happens once, after the cap decision | Conservative by choice, which systematically **under**-delivers by up to half an increment — a trade-off a clinician should confirm is the right direction (engine assumption 9) | clinician |
| H-13 | Insulin stacking from a dose the app does not know about | User injects, then recalculates minutes later | Double dose → severe hypoglycaemia | | | IOB subtracted from the correction: `SR-7`, `SR-7a`, the whole `R6` suite. IOB comes from the actual injection log, not from suggestions: `apps/mobile/tests/injectionLog.test.tsx` → `insulin on board comes from the injection log`, `the engine sees the dose that was actually taken`, `end to end: a logged dose reduces the next correction` | **NO duplicate-dose guard beyond IOB** (engine assumption 12): calling twice in two minutes returns the same number twice and nothing remembers a dose was delivered. **IOB reduces the correction only, never the food bolus**, so the second food bolus is unreduced | clinician |
| H-14 | Insulin on board under-stated late in the window | 3 h after a dose, the model still reports 32.5 % active where a published exponential curve is near 10 % | Under-correction of a genuine late high → prolonged hyperglycaemia | | | Bilinear model documented against published curves, with the direction of error stated explicitly (engine assumption 6). Conservativeness proven relative to linear: `SR-7c`, `P8 bilinear IOB decays monotonically, stays in [0, units], and never dips below linear`. Model is swappable: `SR-7b` | **The knee values are engineering choices fitted to no published curve.** The README names this trade-off as the specific thing to review. The error direction is safe for stacking and unsafe for a late high | clinician |
| H-15 | Full meal dose given while glucose is below target with insulin still active | Glucose 75, target 110, 4 U active, 60 g carbs → 4.0 U recommended | Hypoglycaemia | | | A warning fires without changing the number: `SR-17`, `R12 > warns on the 75 / 110 / 4 U / 60 g case without changing the dose`; `P9 a warning never changes the dose number`. Fires on exactly that condition and nothing else: `SR-17a`. UI copy: `apps/mobile/src/copy.ts` `BELOW_TARGET_WITH_IOB`. **An alternative policy now exists and is tested** — `iobPolicy: 'reduce-total'` gives **0 U** for this same case: `SR-18`…`SR-18e`, `R14`, and both policies are covered by the differential harness | **Still warning-only BY DEFAULT — the dose is unchanged unless a caller opts in, and nothing in the app opts in.** What changed is that there is now something to choose between, documented side by side in the engine README. **Both arms carry a hazard**: the default risks hypoglycaemia; `'reduce-total'` suggests 0 U for a 60 g meal the user will probably eat anyway, risking the opposite error. A clinician must pick, and may want a partial reduction that neither implements (engine assumption 16) | clinician — **highest priority** |
| H-15a | Meal eaten with no insulin at all, because the dose was reduced to zero | `iobPolicy: 'reduce-total'` is selected and a low glucose plus insulin on board floors a 60 g meal dose to 0 U | Hyperglycaemia; repeated, contributes to long-term harm | | | **The policy is not the default and nothing in the app selects it.** Floor behaviour and breakdown are asserted: `SR-18c`, `R14 > a huge IOB floors the dose at zero rather than going negative`. The `BELOW_TARGET_WITH_IOB` warning still fires: `R14 > still warns below target, now alongside a changed number` | **No control beyond the warning if the policy is ever selected.** The engine cannot know whether the user went on to eat. Whether suggesting 0 U is acceptable, or the engine should refuse rather than suggest zero for a real meal, is open (engine assumption 16) | clinician |
| H-25 | A meal photograph, possibly containing third parties, is sent to a third-party model | The photo flow is enabled and a photograph is uploaded for estimation | Privacy harm rather than clinical harm; and for a bystander, harm with no consent at all | | | EXIF/GPS stripped twice — on device before upload, and again on the server (`apps/api/insuliscan_api/vision/exif.py`, 28 byte-level tests). Photo never stored by app or server. Only the estimate is logged. The endpoint refuses to run without `VISION_DEMO_ACK=own-photos-only`, restricting it to the developer's own meals. A failed strip means the photo is **not sent** | **The legal basis is unresolved**: [data-protection.md](../data-protection.md) item 17, the cross-border-transfer question, is open and is the one that decides whether a hosted model is viable at all. Stripping EXIF does nothing about a face in the frame (item 18). A SHA-256 prefix of the photo IS logged, which item 11 covers. The demo guard is a guard against forgetting, not a security control | lawyer — **blocker for anyone else's photo** |
| H-26 | The illustrative units range is read as a dose | Review screen shows "about 7.5 to 14.5 U at your ratio" and the user dials one of those numbers | Over- or under-dose, from a figure that was never a dose suggestion | | | Single fenced function `apps/mobile/src/illustrative.ts`: **not rounded to a pen increment**, so it is visibly not dialable; no correction, IOB, cap or gate; output feeds no state, storage or engine input; labelled an illustration and accompanied by "It is not a dose". Tested in `review.test.tsx` → `rule 4`, including that the figure is never a pen multiple | **It is still a units figure on a screen next to a meal.** cv-plan asks for it because a gram band is abstract where a unit band is a judgement, but whether an unrounded number is actually read as non-dialable is a usability question nobody has tested. This is the one place the app's "no dose arithmetic" rule is deliberately bent | clinician + usability |
| H-16 | Parameters wrong for the user | ICR or ISF mistyped, or never set by a professional | Systematically wrong doses in either direction | | | Plausibility bounds on every parameter: `SR-4c`, `SR-4d`, `SR-4e`, `SR-4f`. Parameter sets are append-only and versioned, never edited in place: `apps/mobile/tests/storage.test.ts` → `parameter sets are versioned, never edited in place`; `int4range` + exclusion constraint in migration 0001 | **Bounds are engineering guesses at "sane adult ranges"** (engine assumption 11) and will refuse legitimate paediatric, pregnancy and severely insulin-resistant cases. Nothing can verify a professional set them | clinician |
| H-17 | Activity reduction applied wrongly | User reports 50 % reduction for exercise that has already finished | Under-dose, or a reduction applied at the wrong time | | | Reduction capped at 50 %, applied to the total after correction and IOB: `SR-8`, the `R7` suite; out-of-range refused `SR-4f` | **Not time-aware at all**: no distinction between before, during and after exercise (engine assumption 8) | clinician |

## D. Software integrity

| ID | Hazard | Hazardous situation | Harm | Sev | Prob | Existing control | Residual risk (not a rating) | Owner |
|---|---|---|---|---|---|---|---|---|
| H-18 | Engine behaviour diverges from its documented rules | A refactor silently changes a boundary; the documentation still describes the old behaviour | Any of the above, undetected | | | Independent Python reference transcribed from the README (not the source), 5,125 cases compared on outcome, reason code, dose and every breakdown field to 1e-12: `packages/dosing-engine/differential/`. Mutation-tested (cap 15→16 U produces 10 disagreements; flipped tie-rounding produces 9). 100 % branch coverage enforced in CI. Every safety rule traced: [traceability.md](../traceability.md) | **The same author wrote the README and the TypeScript**, so this is a second expression of one understanding, not an independent one — stated in the harness's own documentation. It catches transcription slips, not a shared misconception | engineering (independent review) |
| H-19 | Non-numeric or impossible input coerced into a dose | `NaN` propagates through the arithmetic and emerges as a number | Arbitrary wrong dose | | | Every non-finite input refused with `NON_FINITE_INPUT`, never coerced: `SR-4`, the full `R4` NaN/Infinity table. Every refusal carries a reason and no dose: `SR-4j`. Engine never throws for an expected condition: `SR-13`, `P1 never throws, and always returns a known kind` | None identified | — |
| H-20 | Non-deterministic dose for identical input | Hidden clock or randomness makes the suggestion irreproducible, and an incident cannot be investigated | Unexplainable advice; loss of auditability | | | Engine is a pure function with no clock and no randomness: `SR-14`, `R11 > same input, same output, every time`; ADR [0002](../adr/0002-on-device-dosing-engine.md). Every result carries a full breakdown: `SR-11`, `P7 the breakdown total always equals the reported dose` | None identified for the engine. The CV component (Variant B) would introduce a non-deterministic input upstream of it | engineering |
| H-21 | Clinical record altered or destroyed, so a past suggestion cannot be explained | A bug, or a misguided cleanup, rewrites `dose_calculations` | Incident cannot be investigated; patient harm is unattributable | | | `forbid_update_delete()` trigger on every clinical table, migration 0001: `apps/api/tests` → `append-only applies to every clinical table`; mobile mirror `the schema rejects impossible rows, like the server does`. Erasure requires **both** `SET LOCAL insuliscan.allow_erasure` **and** membership of a dedicated role, with an `audit_log` row per use (migration 0002) | The erasure escape hatch exists by necessity and is a deliberate hole with two locks on it. A three-valued-logic bug that silently opened it (`<>` versus `IS DISTINCT FROM`) was found and fixed — evidence the gate needs review, not that it is now correct. **The GDPR-erasure-versus-device-record-retention conflict is unresolved** ([data-protection.md](../data-protection.md) open item 13) | lawyer + regulatory consultant |

## E. Use-related, outside the software

| ID | Hazard | Hazardous situation | Harm | Sev | Prob | Existing control | Residual risk (not a rating) | Owner |
|---|---|---|---|---|---|---|---|---|
| H-22 | User relies on the application beyond its intended use | Pump user, child, pregnancy, or mmol/L market adopts it anyway | Any of the above, with none of the assumptions holding | | | Intended use and contraindications drafted in [intended-use.md](intended-use.md); "Prototype — not for real dosing" banner on every result screen | **NONE in software.** No age input, no regimen check, no unit setting — none of the exclusions is enforced or even asked about. The banner is the only barrier and it is a prototype measure, not a product control | clinician + regulatory |
| H-23 | User treats a suggestion as an instruction | Screen is read as "inject 6 U" rather than "consider 6 U" | Loss of the human check the entire safety model depends on | | | Copy reviewed for every machine code: `apps/mobile/tests/variants.test.tsx` → `copy covers every machine code`; no dose number on refusal or lockout screens | **No usability or human-factors testing has been performed at all.** Every claim about how a user reads these screens is an engineer's assumption | usability + clinician |
| H-24 | This document mistaken for a completed risk assessment | A reader sees a filled-in ISO 14971-shaped table and assumes the analysis is done | False confidence; hazards shipped unassessed | | | The banner at the top, the empty severity and probability columns, and the explicit statement that no engineer may fill them | The document still *looks* authoritative. Mitigated only by its own disclaimers, which is weak | the project owner |

---

## Assumptions in this document that need review

| # | Assumption | Who should decide |
|---|---|---|
| 1 | That these 27 hazards are a reasonably complete set — they are a developer's view and almost certainly are not | clinician + risk-management professional |
| 2 | The harm descriptions, which are an engineer's understanding of clinical consequence | clinician |
| 3 | That "existing control" and "residual risk" are separable the way this table separates them | risk-management professional |
| 4 | That residual risk can be usefully stated before severity and probability are filled | risk-management professional |
| 5 | The hazard groupings (A–E), chosen for readability rather than from any standard's taxonomy | risk-management professional |
| 6 | That controls proven only by unit tests count as controls at all, rather than as evidence a design intent was implemented | risk-management professional |
| 7 | That H-15 is the highest-priority clinical question. It is the engine README's own view, and I have carried it forward rather than assessed it | clinician |

## Facts that must be verified against current primary sources

1. The current edition of **ISO 14971**, and of **ISO/TR 24971** guidance, including the required
   structure of a risk management file — this table's columns were chosen from the brief, not from the
   standard's text.
2. Whether a risk management **plan** must exist before hazard analysis begins (it does not exist here).
3. Whether the severity and probability scales must be defined and justified in the plan before any cell
   can be filled, and who is competent to define them.
4. Whether "residual risk" must be a rating in a conformant file, which would make this document's prose
   column non-conformant in form even if useful in substance.
5. Whether benefit-risk analysis is required for residual risks that cannot be reduced further, and what
   evidence it needs.
6. What post-market surveillance obligations feed probability estimates back into this table, and
   therefore what must be built to collect that data.
