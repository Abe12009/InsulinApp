# Intended use — draft, two variants

> **PROTOTYPE. NOT FOR REAL DOSING.** Synthetic data only.
>
> **This document was written by the developer.** It has not been reviewed by a clinician, a lawyer, or a
> regulatory professional, and it is not a completed assessment of anything. It exists so that those
> people have something concrete to correct. Where it names a regulation, treat that as "here is the
> instrument someone should look up", not as a statement of what the instrument says — see
> [§5](#5-facts-that-must-be-verified-against-current-primary-sources).
>
> **No classification is asserted anywhere in this document, in either direction.**

## Why two variants

The repository currently contains a complete dose calculator with manual carbohydrate entry, and a
*plan* for computer-vision carbohydrate estimation ([cv-plan.md](../cv-plan.md)) with no model written.
That is a genuine fork in the product, not a phasing detail: the two variants make different claims to a
user, and the choice should be made deliberately and early rather than discovered after the code exists.

Both variants are described below as if finished. **Neither is finished.** Variant A's calculation
engine exists and is tested; its clinical parameters are unreviewed placeholders
([15 of them](../../packages/dosing-engine/README.md#assumptions-a-clinician-must-review)). Variant B
has no implementation at all.

---

## Variant A — dose calculator, manual carbohydrate entry

### Draft intended-use statement

> InsuliScan is a mobile software application intended to assist adults with insulin-treated diabetes
> mellitus who administer rapid-acting insulin by pen in a multiple-daily-injection regimen. The user
> enters the carbohydrate content of an intended meal in grams, a current capillary blood-glucose
> reading in mg/dL, and the time that reading was taken. Using carbohydrate ratio, correction factor and
> target values configured by or with the user's healthcare professional, together with insulin
> previously recorded by the user in the application, the application calculates and displays a
> suggested mealtime insulin dose for the user's consideration.
>
> The application does not administer insulin. Every suggestion is presented for review and must be
> accepted by the user, who dials and delivers the dose manually on their own pen. The application is
> intended for use by the patient themselves, in a home or community setting, as an adjunct to — and
> never a replacement for — the dosing instructions given by their healthcare professional.

### Indications for use

- Adults (see contraindications on age) with type 1 or insulin-treated type 2 diabetes mellitus.
- Multiple daily injections of **rapid-acting analogue insulin by pen**, in **0.5 U or 1.0 U** dial
  increments (the only two the engine accepts — `SR-4g`).
- Self-monitoring of blood glucose by **capillary fingerstick**, reported in **mg/dL**.
- A carbohydrate ratio, correction factor and glucose target **set by a healthcare professional**.
- A user willing and able to count or estimate the carbohydrate content of their own meals — the
  application does not do this in Variant A.

### Contraindications and excluded populations

Each of these is excluded because the software either actively refuses it or has never been designed for
it. The second column says which, because "refused by the code" and "never considered" are very
different kinds of exclusion and only the first is a safety control.

| Excluded | Why, in the code as it stands |
|---|---|
| Children and adolescents | Dose caps and plausibility bounds are adult guesses. The 15 U soft cap is not weight-based, so a 20 kg child and a 100 kg adult get the same cap (engine assumption 5). Not refused by the software — it has no age input at all. |
| Pregnancy | Insulin requirements change rapidly through pregnancy; nothing here models that. Not refused. |
| Insulin pump or closed-loop (automated insulin delivery) users | The IOB model assumes discrete pen boluses. Basal rates, temporary basal and automated microboluses are not represented. Not refused. |
| Regions and users working in **mmol/L** | The application is mg/dL only, with **no unit-confusion guard** (engine assumption 15). A 7.8 mmol/L reading entered as `7.8` would be rejected as implausible, but `78` would be accepted as a dangerous-looking low. This is the single most alarming gap in the current build for an international product. |
| Users whose parameters fall outside the plausibility bounds | ICR outside 1–150, ISF outside 5–300, target outside 70–180 are refused (`SR-4c`, `SR-4d`, `SR-4e`). Severely insulin-resistant users may legitimately sit outside these and will be locked out. Refused by the code, but possibly for the wrong reason. |
| Users with impaired hypoglycaemia awareness, or who cannot reliably read and act on the confirmation screens | The entire safety model rests on a human reading a screen and confirming. **No human-factors or usability study has been performed.** Not refused — unassessable by software. |
| Mixed, premixed, or long-acting-only regimens | The IOB curve is a rapid-acting-analogue shape (engine assumption 6) and there is no basal concept. Not refused. |
| Anyone using it without a healthcare professional having set their parameters | Nothing in the software can verify this. Not refused. |

### What the application explicitly does **not** claim

- It does **not diagnose** diabetes or any other condition.
- It does **not treat** anything. It administers no insulin and connects to no delivery device.
- It does **not replace clinical judgement** or the dosing plan given by a healthcare professional.
- It does **not detect, predict or warn of hypoglycaemia.** When a reading is below 70 mg/dL it refuses
  to suggest a dose and shows a generic rule-of-15 protocol (`SR-1`, `SR-1a`), which is **not**
  individualised by weight, by insulin on board, or by how low the reading is (engine assumption 3).
- It does **not titrate or recommend changes to** carbohydrate ratio, correction factor or target.
- It does **not** use continuous-glucose-monitor data or trend arrows. A reading that is 65 and falling
  and a reading that is 65 and rising are treated identically (engine assumption 4).
- It does **not** track carbohydrates already eaten; only insulin is tracked (engine assumption 7).
- It does **not** detect that a dose was already given minutes ago beyond its IOB calculation — there is
  **no duplicate-dose guard** (engine assumption 12).
- It does **not** verify the device clock. It narrows clock error by taking elapsed time from two clocks
  and believing the larger, but a wall clock moved backwards between sessions is undetectable
  (`SR-16b`, engine assumption 13).

---

## Variant B — Variant A plus CV-assisted carbohydrate estimation

### Draft intended-use statement

> *(Everything in the Variant A statement, plus:)*
>
> As an aid to carbohydrate entry, the user may photograph an intended meal. The application analyses
> the photograph and presents an **estimated** carbohydrate content together with a plausible range, and
> the identified dish for the user to confirm. The estimate is advisory and is presented for the user to
> accept or replace. **No dose calculation occurs until the user has actively confirmed or corrected a
> carbohydrate value**; the estimate is never used for dose arithmetic on its own.
>
> Photographic carbohydrate estimation is an aid to the user's own carbohydrate counting, not a
> substitute for it. Users must retain the ability to count carbohydrates without the application.

### What changes in the indications

Added: a user able and willing to **check** an estimate rather than accept it — which is a skill
assumption, and one the design must not quietly rely on. Added exclusion: dishes outside the controlled
list the model was evaluated on, where the application must abstain rather than guess
([cv-plan.md §2](../cv-plan.md); the abstention path is already specified and already measured by the
evaluation harness).

### Additional non-claims specific to Variant B

- The estimate is **not** a measurement. It does not claim an accuracy figure, because no acceptance
  threshold has been set — the evaluation report reproduces that table **empty**, with a "set by:
  clinician" column ([tools/cv-eval](../../tools/cv-eval/README.md)).
- It does **not** identify ingredients invisible in a photograph. Oil, sugar in tea, and the flour
  thickening a soup are the known failure cases and are documented as such.
- It does **not** weigh anything. A photograph has no scale without a reference object.
- It does **not** improve with use on a user's own meals. There is no personalisation.

### The hazard Variant B adds that Variant A does not have

Variant A's carbohydrate number is wrong when the *user* is wrong. Variant B's can be wrong when the
user is right and the model is wrong — and the user's job becomes *detecting* that, which is a harder
task than the one they had before. [cv-plan.md §2](../cv-plan.md) names this as automation bias and
treats it as a design problem; the risk matrix carries it as a hazard with **no human-factors evidence
behind any of the proposed mitigations** ([risk-matrix.md](risk-matrix.md), H-02 and H-22).

The confirmation gate (`SR-3`) is a real, tested control: the engine refuses carbohydrates not marked as
human-confirmed. What it cannot do is make the confirmation *meaningful*. A user who taps "confirm" out
of habit has satisfied the gate and defeated its purpose. Whether the proposed anti-rubber-stamp
measures work is an empirical question about people, answerable only by usability testing that has not
been done.

---

## How the choice between A and B changes the likely classification

**I am not qualified to classify this software, and this section does not attempt to.** What follows is
the *structure of the question* and the instruments a regulatory consultant would consult, so that the
consultant can be briefed efficiently rather than from scratch.

### What is probably common to both variants

Both variants end with **a number that a human acts on by injecting a drug**. The arithmetic is
identical; `SR-3` means the dose path cannot tell whether a human typed the carbohydrate figure or
confirmed an estimate of it. So the first question — *is this a medical device, and if so at what risk
class* — is driven primarily by **what the output is used for**, which both variants share.

A consultant should assess whether that reasoning holds, or whether the **provenance** of the
carbohydrate figure changes the analysis independently of the output.

### What Variant B plausibly adds to the assessment

Each of these is a question for a consultant, not a conclusion:

1. **A second failure path upstream of the gate.** Does a software component that produces a clinical
   input, behind a human confirmation step, attract requirements of its own — or is it absorbed by the
   confirmation?
2. **A component whose behaviour changes between releases.** A model update changes outputs without any
   change to the dosing rules. Does that require a pre-agreed change-control plan, and does shipping a
   new model version constitute a change requiring notification or re-assessment?
3. **AI-specific obligations.** Does legislation addressing AI systems apply in addition to medical-device
   legislation for the chosen markets, and if so, on what timetable and with what overlap?
4. **Training-data provenance and representativeness.** The planned dataset is Moroccan home cooking
   collected by a small number of people ([collection protocol](../../tools/cv-eval/docs/collection-protocol.md)).
   What are the obligations around dataset documentation, bias assessment, and performance claims for
   populations not represented in it?
5. **Human factors become load-bearing rather than supporting.** In Variant A the user is the source of
   the carbohydrate number; in Variant B they are its reviewer. Does that shift the usability-engineering
   requirement, and what evidence is expected for it?
6. **Photographs of meals as personal data.** Already queued as open legal questions in
   [data-protection.md §4 and the meal-photograph section](../data-protection.md) rather than answered
   here.

### Instruments a consultant should apply

Named so the brief is concrete. **I have not verified the current text of any of these and may be
wrong about which are relevant** — see §5.

- **EU:** Regulation (EU) 2017/745 (MDR) — the Annex VIII classification rule addressing software
  intended to provide information used for diagnostic or therapeutic decisions, and the MDCG guidance on
  qualification and classification of software. Also: whether a general safety and performance
  requirement on usability engineering applies, and what conformity-assessment route follows from the
  class.
- **US:** whether the application is a device following section 3060 of the 21st Century Cures Act and
  the FDA's clinical-decision-support software guidance; whether an insulin dose calculator sits inside
  or outside enforcement discretion; the applicable premarket pathway if it is a device; and whether a
  predetermined change control plan is available for the Variant B model.
- **Morocco:** the applicable medical-device registration requirement and the authority responsible.
  **I do not know this with enough confidence to name a statute**, and deliberately have not — this is a
  question for a Moroccan regulatory consultant, handled the same way
  [data-protection.md](../data-protection.md) handles Law 09-08 and the CNDP.
- **Cross-cutting standards** a consultant would expect to see applied: risk management (ISO 14971),
  software lifecycle (IEC 62304 — see [software-lifecycle.md](software-lifecycle.md)), usability
  engineering (IEC 62366-1), health-software product requirements (IEC 82304-1), and a quality management
  system (ISO 13485). Current editions must be checked.

### One thing worth saying before anybody picks

**A lower classification is not a goal.** The obvious temptation, having drafted two variants, is to
prefer A because it looks easier to place. That is the wrong frame. Variant A is a **narrower product**
that does less for the user and leaves carbohydrate counting — the hardest and most error-prone part of
the task — entirely to them. If Variant B is worth building, the reason is that it helps; if the
regulatory burden makes it unviable, that is a finding, not something to engineer around by relabelling.

Narrowing an intended-use statement to reach a lower class, while expecting users to use the product for
more than it claims, is the specific failure mode that gets dose-calculator apps into trouble. The
intended-use statement must describe what people will actually do with it.

---

## Assumptions in this document that need review

Everything below was chosen by an engineer because a draft needs a position. None is a decision.

| # | Assumption | Who should decide |
|---|---|---|
| 1 | Adults only, with age as a contraindication rather than a software check | clinician |
| 2 | Pen users in an MDI regimen; pumps and closed-loop excluded | clinician |
| 3 | mg/dL only, with mmol/L as an exclusion rather than a feature gap to close before release | clinician + regulatory |
| 4 | Capillary fingerstick readings; CGM out of scope | clinician |
| 5 | Rapid-acting analogue insulin only | clinician |
| 6 | "Adjunct to, never a replacement for" as the framing of the suggestion | clinician + regulatory |
| 7 | That parameters are set by a healthcare professional, which the software cannot verify | clinician |
| 8 | That the user retains independent carbohydrate-counting ability (Variant B) | clinician |
| 9 | Both variants are the same product at different scopes, rather than two products | regulatory consultant |
| 10 | Target markets of EU, US and Morocco, inferred from the data-protection document | the project owner |
| 11 | The exclusion list is complete — it is almost certainly not | clinician |

## 5. Facts that must be verified against current primary sources

My knowledge has a cutoff and regulation moves. **Nothing in this document should be relied on without
checking the following against current primary sources.** Items marked ⚠ are ones where I have
low confidence and have deliberately avoided being specific.

1. EU MDR 2017/745 Annex VIII — the current text of the software classification rule, and any amendment
   or corrigendum since.
2. The MDCG guidance on qualification and classification of software: current version, and whether it
   has been superseded.
3. The US position: section 3060 of the 21st Century Cures Act, the FDA clinical-decision-support
   software guidance (current version), and the mobile medical applications policy.
4. ⚠ Whether insulin dose calculators have been treated as regulated devices in the US, under what
   product code, and whether any existing clearance would serve as a predicate.
5. The FDA predetermined change control plan route: current guidance status and whether it covers a
   component like Variant B's.
6. ⚠ The EU AI Act's interaction with medical-device software — whether a device in this class is
   in scope, and on what timetable.
7. ⚠⚠ **Morocco: the medical-device law, the registering authority, and whether CE marking or FDA
   clearance shortens the route.** I have deliberately named no statute here. This is the single item in
   this document where I am least able to help.
8. Current editions of ISO 14971, IEC 62304, IEC 62366-1, IEC 82304-1 and ISO 13485.
9. ⚠ Whether a carbohydrate-calculator-only product has ever been treated as a non-device in any
   target market, and on what reasoning.
10. Whether "adjunct to clinical judgement" language has any bearing on classification, or none.
