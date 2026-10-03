# What must happen before any real person uses this

> **PROTOTYPE. NOT FOR REAL DOSING.** Synthetic data only.
>
> **This document was written by the developer.** The ordering below is my reasoning about dependencies,
> not a validated plan, and a regulatory consultant will almost certainly add items an engineer cannot
> see. Where I am uncertain I have written the uncertainty down rather than smoothing it over.

## Step 0 — Today: nobody, including the author

**No person with diabetes should use this software to decide an insulin dose, and that includes the
person who wrote it.** Not as caution-by-default — because of specific, named, unanswered facts:

- The clinical parameters are **15 engineering placeholders**, and the engine README names one of them
  (full food bolus below target with insulin active) as the most important open question in the
  system ([risk-matrix.md](risk-matrix.md) H-15).
- A **unit-confusion hazard with no control at all** (H-07): mg/dL only, no guard, in a market where
  mmol/L is common.
- **No usability testing of any kind**, while the entire safety model rests on a human reading a screen
  and confirming (H-23).
- **No legal basis established** for processing health data, and the CNDP instrument question is
  unanswered ([data-protection.md](../data-protection.md) open items 6 and 7).

The "Prototype — not for real dosing" banner on every result screen is the only barrier, and a banner is
not a control.

---

## The ordering, and why

Items 1–4 are **blockers on each other** and must happen roughly in sequence. Items 5–9 can largely run
in parallel once 1–3 are done. Items 10–12 are gates immediately before and after first human use.

```
1 clinician review ──┬─→ 2 freeze intended use ──→ 3 classification opinion ──→ 5 lifecycle processes
                     └─→ 4 complete the risk file ←────────────────────────────┘
                                                   ↘ 6 legal (parallel, own blockers)
                                                   ↘ 7 close the no-control gaps
                                                   ↘ 8 usability engineering
                                                        ↘ 9 independent software review
                                                             ↘ 10 clinical evaluation
                                                                  ↘ 11 QMS + PMS before release
                                                                       ↘ 12 post-market
```

---

## 1. Clinician review of every clinical number — blocks almost everything

**Owner: a diabetes clinician (endocrinologist or diabetes specialist).** First, because the risk file
cannot be scored, the safety class cannot be determined, and no evaluation can be designed until the
clinical content is real rather than placeholder.

What needs deciding, already enumerated so the review is efficient rather than open-ended:

- The **15 assumptions** in
  [the engine README](../../packages/dosing-engine/README.md#assumptions-a-clinician-must-review).
  Highest priority, by the README's own assessment and carried forward into H-15: whether a full food
  bolus below target with insulin on board should reduce the dose, block it, or only warn as it does now.
- `LARGE_MEAL_CARBS_G = 150` in `apps/mobile/src/thresholds.ts`, flagged in its own docstring.
- The CV evaluation harness's **33 assumptions**
  ([tools/cv-eval/README.md](../../tools/cv-eval/README.md)) — the clinician's are rows 1–3, 16, 30 and
  33; a statistician owns 25–29 and 31–32; a dietitian owns 9–11, 14 and 18–23.
- Whether the **exclusion list** in [intended-use.md](intended-use.md) is complete. It is a developer's
  list and almost certainly is not.
- The **harm column** in [risk-matrix.md](risk-matrix.md), which is an engineer's understanding of
  clinical consequence.

**Uncertain:** I do not know whether one clinician's sign-off is sufficient, or whether this needs a
panel, a specialist in insulin dosing specifically, or an independent clinical expert distinct from any
future clinical investigator. **Question for a regulatory consultant.**

## 2. Freeze one intended-use statement

**Owner: the project owner, with the clinician from item 1.** Pick Variant A or Variant B
([intended-use.md](intended-use.md)) and commit to it. Everything downstream — classification, the risk
file's scope, the evaluation design, the dataset work — branches on this, and leaving it open means doing
parts of both.

**Not an engineering decision**, and explicitly not one to make by picking whichever looks easier to
place.

## 3. Regulatory classification opinion

**Owner: a regulatory consultant, per market.** For the frozen variant and the actual target markets,
answer: is it a medical device; at what class; by what conformity-assessment or premarket route; and what
does that oblige.

Brief the consultant with [intended-use.md §"How the choice … changes the likely classification"](intended-use.md),
which lays out the question structure and the instruments without attempting answers.

**Uncertain, and these are the consultant's questions rather than facts I am withholding:**

- Whether the human confirmation step and manual dialling reduce the class, or are simply assumed.
- Whether a carbohydrate calculator alone would be treated differently from one that also corrects for
  glucose.
- Whether Variant B's model attracts obligations of its own behind the confirmation gate.
- ⚠ **Which markets are even being targeted.** I inferred EU, US and Morocco from
  [data-protection.md](../data-protection.md). That inference should be confirmed before anyone is paid
  to research three jurisdictions.

## 4. Complete the risk management file

**Owner: clinician plus a risk-management professional.** [risk-matrix.md](risk-matrix.md) is the
engineering input, not the file. To become one it needs: a risk management **plan** written first
(including the severity and probability scales and the acceptability criteria), the two empty columns
filled, residual risks rated and either accepted or further controlled, benefit-risk analysis for what
cannot be reduced, and a completeness check that every hazard has a control and every control traces to a
requirement.

**Uncertain:** whether the prose "residual risk" column in that document is acceptable in form or must
become a rating; and whether a risk management plan must predate hazard identification, which would mean
[risk-matrix.md](risk-matrix.md) was written out of order. **Question for a regulatory consultant.**

## 5. IEC 62304 lifecycle process gaps

**Owner: engineering, scoped by the class from item 3.** The full assessment is in
[software-lifecycle.md](software-lifecycle.md). The gaps that are genuinely missing rather than partial:
a development plan, a requirements specification (safety rules are traced but nothing else is specified),
system-level testing, a release process (every package is `0.0.0`), SOUP anomaly review for every
dependency, a defect log, impact analysis on change, and **a review step by somebody other than the
author**.

Two items from that document that deserve surfacing here because they are substantive, not procedural:

- The mobile tests run against **`node:sqlite`** while the app ships **`expo-sqlite`** — the component
  under test is not the component that ships, and `expo-sqlite` sits in the path of the insulin-on-board
  calculation (H-13).
- Dependency ranges are mixed (`^`, `>=`, one exact pin), so the tested configuration and a future
  installed configuration can legitimately differ.

## 6. Legal and data protection — parallel track, own blockers

**Owner: a data-protection lawyer, plus the Moroccan CNDP process.** **Twenty-one** open items are
already enumerated in [data-protection.md §7](../data-protection.md) — one (item 15) marked resolved with
a residual question, the rest open. Items 16–21 concern meal photographs and apply to Variant B only.
Two are hard blockers on any real data:

- **Item 7:** what CNDP instrument is required before any real health data is processed — declaration or
  prior authorisation — and any data-residency constraint that follows. **Nothing real may be stored
  until this is answered.**
- **Item 6:** which lawful basis applies to each consent purpose, and specifically whether consent is the
  *wrong* basis for health-data processing, since consent must be freely withdrawable and a dosing app
  that degrades on withdrawal is not offering a free choice.
- **Item 13** is a genuine conflict rather than a gap: **GDPR erasure versus medical-device record
  retention.** Device regulation tends to require that records of what a device advised be retained for
  surveillance and incident investigation; Art. 17 can require their erasure. Sharpest for
  `dose_calculations`, which exists precisely so a past suggestion can be explained years later.
  **Needs a lawyer and a regulatory consultant in the same conversation**, not either alone.

A DPIA is listed there as mandatory and not started. Variant B adds the meal-photograph questions in the
same document.

## 7. Close the hazards that currently have no control

**Owner: engineering, after a clinician decides what the behaviour should be.** From
[risk-matrix.md](risk-matrix.md), the rows whose control column says **NONE**:

- **H-07 unit confusion** — either build mmol/L properly with a guard, or enforce the exclusion in
  software rather than in a document. A documented exclusion that the software does not enforce is not a
  control.
- **H-22 out-of-scope use** — there is no age input, no regimen question, no unit setting; not one
  exclusion from the intended-use statement is enforced or even asked about.
- **H-13 duplicate dosing** — no guard beyond IOB; calling twice in two minutes returns the same number
  twice.
- **H-11 pen dead zone** — 0.25 U silently becomes 0 U.
- **H-03 hidden carbohydrate** (Variant B) — documented and measured, mitigated nowhere.

## 8. Usability and human-factors engineering

**Owner: a usability professional with clinical input.** Currently **zero evidence of any kind.** Every
claim this project makes about how a user reads a screen is an engineer's assumption, including the ones
load-bearing for safety: that the type-it-back echo catches a decimal slip, that two taps are a
meaningfully stronger confirmation than one, that a no-prefill injection screen reduces mis-dialling, and
(Variant B) that anti-rubber-stamp measures defeat automation bias.

Needs: a use-specification, identification of use errors and hazard-related use scenarios, formative
evaluation, and summative validation with representative users. **Uncertain:** whether summative
validation must use the final design and a specified participant count, and whether people with
impaired hypoglycaemia awareness must be represented. **Question for a regulatory consultant.**

## 9. Independent software review

**Owner: a reviewer who did not write this code.** Called out separately from item 5 because it is the
specific hole the existing verification cannot fill. The differential harness is good evidence — 5,125
cases, mutation-tested — but its own documentation records the limitation: the same author wrote the
README and the TypeScript, so it is a second expression of one understanding. It catches transcription
slips, not shared misconceptions. **Nobody but the author has read this code.**

## 10. Clinical evaluation

**Owner: clinician plus regulatory consultant.** What evidence shows the software performs as intended
and that its benefits outweigh its risks. Blocked on items 1–4: evaluating placeholder parameters would
evaluate the wrong device.

**Uncertain, all of it:** whether a literature-based evaluation can suffice or a clinical investigation is
required; whether an investigation needs ethics approval and in which jurisdictions; whether Variant B's
model requires its own performance study separate from the dosing logic; what endpoint would be
acceptable — and specifically whether the acceptance thresholds the CV harness leaves empty must be set
*before* any evaluation begins, so the result cannot be read as a pass retrospectively. **All of these
are questions for a regulatory consultant.**

Item worth noting: the harness was deliberately built before any model, and its acceptance table prints
empty with a "set by: clinician" column, so this ordering is already encoded in the tooling.

## 11. Quality system, release controls and surveillance plan — before first human use

**Owner: the project owner.** A quality management system, a release process with records, a
post-market surveillance plan, a complaint and incident-reporting route, and a cybersecurity assessment
(none of which exists). **Uncertain:** whether a QMS must be certified before any human use or only
before market placement, and whether a limited clinical investigation changes that. **Question for a
regulatory consultant.**

## 12. After first human use

Post-market surveillance feeding real incident data back into the probability column of
[risk-matrix.md](risk-matrix.md) — which currently cannot be filled from anything but judgement, because
there is no field data and no mechanism to collect it. Periodic re-review of the clinical assumptions. A
defined route for a user to report that the app suggested something wrong.

---

## Assumptions in this document that need review

| # | Assumption | Who should decide |
|---|---|---|
| 1 | The ordering above, in particular that clinician review precedes classification | regulatory consultant |
| 2 | That items 5–9 can run in parallel | regulatory consultant |
| 3 | That EU, US and Morocco are the target markets (inferred from the data-protection document) | the project owner |
| 4 | That a single clinician's review is a meaningful unit of sign-off | regulatory consultant |
| 5 | That the hazards with no control (item 7) can be closed by engineering once a clinician specifies behaviour | clinician |
| 6 | That "first human use" is a single identifiable gate rather than several | regulatory consultant |
| 7 | **That this list is complete.** It is a developer's view of a specialist field and is the least reliable thing in this document | regulatory consultant |

## Facts that must be verified against current primary sources

Repeated per document rather than centralised, so none travels without its caveat.

1. Everything in [intended-use.md §5](intended-use.md) — classification instruments for EU, US and
   Morocco, and the current editions of each.
2. Everything in [software-lifecycle.md §6](software-lifecycle.md) — the current edition of IEC 62304,
   the class criteria, and what counts as SOUP.
3. Everything in [risk-matrix.md](risk-matrix.md#facts-that-must-be-verified-against-current-primary-sources)
   — the current edition of ISO 14971 and the required structure of a risk management file.
4. Whether usability engineering (IEC 62366-1) is mandatory here and what its minimum evidence is.
5. Whether a quality system must be certified before first human use.
6. Whether clinical evaluation can be literature-based for this kind of software, and what an
   investigation would require.
7. ⚠ **The Moroccan medical-device route.** Named in no document here because I cannot verify a
   statute, and I would rather leave a gap than write a plausible-looking citation into a regulatory
   document.
8. Whether any of the 24 hazards in [risk-matrix.md](risk-matrix.md) corresponds to a known field problem
   with comparable products, which would inform probability far better than judgement.
