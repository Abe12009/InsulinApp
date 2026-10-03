# Computer-vision meal analyzer — plan

> **PLANNING DOCUMENT. No model code exists, nothing is connected to the dosing engine, and no real
> user photo has been captured or processed.** Every number in this document is either a verified
> citation, a worked example marked as such, or an open parameter for someone else to set.

## Why this document is cautious

The engine already refuses to compute a dose from carbohydrate that no human has confirmed
(`CARBS_NOT_USER_CONFIRMED`, [traceability](traceability.md) SR-3). So a CV module can never put a
number into a dose by itself — it can only put a number in front of a person who must accept it.

That makes the central risk *not* model accuracy. It is that the confirmation step becomes a tap.
A model that is wrong 10% of the time and visibly uncertain is safer than one that is wrong 3% of
the time and always looks confident, because the second teaches the user to stop reading. Most of
the design below is spent on that problem rather than on accuracy.

---

## 1. Approach options

### (A) Vision-language model API

Send the photo to a hosted multimodal model; ask for items and portion estimates.

| | |
|---|---|
| **Accuracy limit** | Good at *naming* food. Poor at *mass*, and for a structural reason: a single RGB photo contains no scale and no depth, so portion size is inferred from priors about how big a plate usually is. Errors are not random — they are systematic per dish type. |
| **Cost** | Per call. At a few meals/day/user it is small per user but scales linearly and never amortises. |
| **Latency** | Network round trip plus inference; seconds, and unpredictable on a weak connection. |
| **Offline** | **None.** The app is otherwise fully offline (ADR 0002); this would be the only feature that stops working on a bus. |
| **Privacy** | The photo leaves the device and the country. Transfer out of Morocco engages Law 09-08's restrictions; a processor agreement and sub-processor chain are needed. See §4. |
| **When wrong** | **The worst failure mode available.** It returns fluent, plausible, specific numbers with no signal that it is guessing. "Couscous with lamb, 95 g carbs" reads identically whether it is accurate or invented. |

### (B) Segmentation + portion/volume estimation + nutrition database

Segment the plate into food regions, estimate volume, convert volume → mass via density, mass →
carbs via a composition table.

| | |
|---|---|
| **Accuracy limit** | Segmentation is the tractable part. **Volume from one RGB image is the unsolved part** — it needs depth, a stereo pair, a fiducial reference, or an assumption. Then density is dish-specific (a tagine's sauce and a couscous mound are not the same), and the composition table adds its own error on top. Three multiplied uncertainties. |
| **Cost** | No per-call fee. Significant build cost, plus licensing a composition table (§3). |
| **Latency** | On-device inference, tens to hundreds of ms for a small segmentation model. Fast and predictable. |
| **Offline** | **Full.** Model and table ship in the bundle. |
| **Privacy** | Strongest: the photo need never leave the device, so there is no transfer question at all. |
| **When wrong** | Fails more *visibly* — a bad mask is something you can show the user and they can see is wrong. But volume errors are silent and compounding. |

### (C) Hybrid — recommended

**Machine names the food. Human states the amount.**

Identification (A's strength, or a small on-device classifier) proposes *what* is on the plate.
Quantity comes from the user, in units a person can actually answer: counts ("two rounds of khobz"),
household measures ("one ladle of harira", "a glass of tea with two sugars"), or a size bracket
against a familiar reference. Carbs come from a composition table applied to that quantity.

| | |
|---|---|
| **Accuracy limit** | Bounded by how well a person estimates their own portion — which is imperfect but is the *same* skill they already use for manual carb counting, and it degrades gracefully. The machine no longer attempts the thing it cannot do. |
| **Cost** | Identification can be on-device (free) or a cheap API; quantity is free. |
| **Latency** | Dominated by the user, which is where friction belongs on a safety-critical input. |
| **Offline** | Full if identification is on-device; degrades to the Phase-0 picker if it is an API and the network is down. |
| **Privacy** | On-device identification ⇒ no transfer. If an API is used, a crop/label request is still a photo leaving the device — no better than (A) on this axis. |
| **When wrong** | Wrong *label* is visible and correctable ("that's batbout, not harcha"). Wrong *quantity* is the user's own estimate, which they already own. Neither produces a confident machine number nobody checks. |

### Recommendation

**(C), and start with no model at all.**

Phase 0 is a structured food picker with household portions and **no CV whatsoever** — then measure
it. Until the no-model baseline is characterised, there is no way to know whether a model helps, and
"users liked it" is not evidence. It is entirely possible that a well-designed picker with Moroccan
dishes and count-based bread entry beats a vision model on carb error, in which case the right
product decision is to ship the picker and drop the camera. That outcome must be reachable by this
plan, or the plan is advocacy rather than evaluation.

---

## 2. Output contract

### Shape

A discriminated union, mirroring the engine's own style so that "no answer" is representable and a
bare number never is:

```ts
type CvResult =
  | { kind: 'ESTIMATE';        items: CvItem[]; total: CarbRange; confidence: number; modelVersion: string }
  | { kind: 'LOW_CONFIDENCE';  items: CvItem[]; reason: CvReason; modelVersion: string }
  | { kind: 'UNRECOGNIZED';    reason: CvReason; modelVersion: string };

interface CarbRange { lowG: number; centralG: number; highG: number }

interface CvItem {
  label: string;              // "khobz (semolina round)"
  quantity: string;           // "2 rounds" - as the USER expressed it
  carbs: CarbRange;
  confidence: number;         // 0-1, this item only
  basis: 'user_count' | 'user_household_measure' | 'reference_object' | 'model_estimate';
}

type CvReason =
  | 'NO_FOOD_DETECTED' | 'TOO_DARK' | 'TOO_BLURRY' | 'PLATE_OBSCURED'
  | 'DISH_NOT_IN_CATALOGUE' | 'CONFIDENCE_BELOW_THRESHOLD' | 'MULTIPLE_PLATES';
```

`LOW_CONFIDENCE` and `UNRECOGNIZED` both route to **fully manual entry** — the flow that exists
today. CV is an accelerator for a path that already works without it, never a prerequisite.

`basis` is load-bearing: it records *how* each quantity was arrived at, so a later evaluation can
separate "the model guessed the mass" from "the user counted the pieces". Without it the two are
indistinguishable in the logs and the evaluation is uninterpretable.

### The engine contract does not change

CV output never reaches `calculateDose`. The only value that does is `confirmed_carbs_g`, as now.
`meals` keeps the CV estimate beside it precisely so the gap between machine and human can be
measured ([ADR 0004](adr/0004-append-only-and-versioned-parameters.md)).

### Making review real rather than ceremonial

1. **The range is the primary object, not the central value.** The screen shows a band — "55–95 g" —
   with the central tick smaller than the bounds. A single number invites acceptance; a visible
   width invites a judgement.
2. **No prefill.** The carbs field starts empty, exactly as the injection-dose field does
   ([apps/mobile/README](../apps/mobile/README.md)). The estimate sits beside the field as text.
   This is the single most important anti-anchoring measure and it is already precedent in this
   codebase.
3. **Per-item acknowledgement, no "accept all".** Each item is confirmed or edited on its own. A
   four-item meal takes four interactions. That is the point.
4. **The dose consequence of the uncertainty, in the user's own numbers.** "At your ratio, this
   range is 4.5 U to 7.5 U." A 40 g band is abstract; a 3 U band is not.
5. **Prompts for what a photo cannot see** — oil used in cooking, sugar in tea, sauce thickened with
   flour, a filling inside the pastry. Asked as questions, not assumed.
6. **The final number is typed, not tapped**, reusing the existing type-it-back echo.

### Automation bias, stated plainly

Showing a plausible number changes the user's behaviour even when they are told it may be wrong, and
the effect grows the longer the system is usually right. This is the mechanism by which a *more
accurate* model can make a product *less* safe: accuracy builds the trust that removes the check.

The design above is mitigation, not a solution. The only honest way to know whether it works is to
measure it, so:

> **Edit rate is an acceptance criterion, not a curiosity.** If users accept the central estimate
> unedited in more than some share of meals, the review step has failed regardless of model
> accuracy, and the feature does not ship. `meals.manual_override` (a generated column, already in
> the schema) is exactly this signal. The threshold is for a clinician and a usability reviewer to
> set — see §3.

Corollary worth stating: **a model good enough to be trusted blindly is a model that must not be
shown next to a dose.** If evaluation ever shows near-perfect accuracy, that argues for *more*
friction, not less, until someone with clinical authority decides otherwise.

### Schema gaps this contract implies

The current `meals` table holds a single `cv_estimated_carbs_g` scalar, `cv_model_version` and
`cv_confidence`. It has **no per-item rows and no low/high range**, and nowhere to record an
`UNRECOGNIZED` / `LOW_CONFIDENCE` outcome. A future migration would need a `meal_items` table and
range columns. **Recorded, not done** — no schema change belongs in a planning phase.

---

## 3. Evaluation protocol

Written before any model is chosen, so the model cannot be chosen to suit the metric.

> **Implemented.** The harness described in this section now exists at
> [`tools/cv-eval/`](../tools/cv-eval/README.md): every metric below, the per-dish coverage register,
> the ground-truth CSV schema, the one-page
> [collection protocol](../tools/cv-eval/docs/collection-protocol.md), the draft
> [dish list](../tools/cv-eval/data/dishes.csv), and the predictor interface. It ships **no model and
> no baseline**, and the acceptance table below is reproduced in its report **empty**. The assumptions
> an engineer had to invent for the code to run are listed for clinician and dietitian review in that
> README.

### Metrics

**Carbohydrate error**

- **MAE** in grams, and **MAPE** — reported together, because MAPE punishes small meals unfairly and
  MAE hides that a 20 g error on a 30 g snack is a disaster.
- **Signed mean error (bias).** *This is the one that matters most and it is usually omitted.* A
  model that is 15 g high on average shifts every dose the same direction, and the error accumulates
  across a day rather than cancelling. A model with worse MAE but near-zero bias may be safer.

**Interval quality** — the low/high range is a safety claim and must be tested as one.

- **Coverage:** share of meals where true carbs ∈ [low, high].
- **Width:** mean and P95 interval width, **always reported with coverage.** Coverage alone is
  trivially gamed by returning 0–400 g for everything. A plan that reports only coverage is
  measuring nothing.

**Dose error — the translation that actually matters**

Carb error is not the outcome; insulin is. For each meal, convert error to units at realistic
ratios and report it after the engine's pen rounding, because an error smaller than half a pen step
is invisible in practice:

```
doseErrorU = | round(carbs_est / ICR) − round(carbs_true / ICR) |   at the pen increment
```

Reported at **ICR = 5, 8, 12 and 15 g/U** (as the brief specifies), per ICR:

- mean and median dose error in units
- **share of meals with dose error > 1 U**
- **share of meals with dose error > 2 U**
- **P95 dose error** — the tail, not the average. A model with a good mean and a bad tail is the
  dangerous shape, and means hide it.

Worked example of why ICR must be swept, *not* a target: a 40 g carb error is 2.7 U at ICR 15 and
8 U at ICR 5. The same model is a different safety proposition for a child than for an adult.

**Stratification.** Every metric broken down by dish, by whether the dish has hidden carbs, by
photo condition (light, angle, occlusion), and by `basis`. An aggregate number over a dataset whose
dish mix does not match Moroccan eating tells you nothing about Moroccan users.

### Datasets

**Nutrition5k** — *verified, 2026-10-03*

- 5,006 plates; per-dish **and per-ingredient mass**; calories, fat, protein, **carbohydrate**;
  overhead RGB-D plus four rotating side videos and depth; official train/test splits and evaluation
  scripts. ([repository](https://github.com/google-research-datasets/Nutrition5k),
  [paper](https://arxiv.org/pdf/2103.03375))
- **Licence: stated only as "Creative Commons V4.0"**, with the terms "You are free to share and
  adapt this data for any purpose, even commercially." The permissive wording is clear but **the
  variant is never named** (BY? BY-SA?), so the attribution and share-alike obligations are
  genuinely unresolved. **Do not treat this as cleared for commercial use** until someone confirms
  the variant in writing — open question §5.
- **Limits that matter here:**
  - Carbs are **derived from USDA composition tables via logged recipes, not assayed.** The
    dataset's own carb figures therefore carry table error. This is a **floor on measurable
    accuracy** — a model cannot be shown to beat it on this data — and it must not be mistaken for a
    target.
  - Google cafeteria food: US/Western, cafeteria plating, controlled rig, consistent lighting.
  - **No North African dishes.** Zero coverage of the foods this product is for.

**Others considered**

| Dataset | Has mass? | Why it is not sufficient |
|---|---|---|
| Food-101 | No | Labels only. Useful for identification, useless for carbs. |
| FoodSeg103 | No | Segmentation masks without mass; helps (B)'s first stage only. |
| UNIMIB2016 | Partial | Italian canteen trays; small; different cuisine. |
| Recipe1M | No | Recipes without served portions. |
| Synthetic / 3D food sets | Synthetic | Useful for volume-model pretraining; sim-to-real gap unquantified. |

**Composition tables** — *verified, 2026-10-03*

A **Moroccan food composition table exists**: an update of the 1984 tables, **587 foods, 38
nutrient components**, compiled to FAO/INFOODS standards
([publication](https://www.sciencedirect.com/science/article/abs/pii/S0889157519301280)), plus a
separate **Composition Table of Moroccan Culinary Recipes**
([record](https://ui.adsabs.harvard.edu/abs/2021E3SWC.31901038E/abstract)) — recipe-level, which is
what mixed dishes such as tagine and rfissa actually need. Both are paywalled; **availability and
commercial-use licensing are unresolved** (open question §5). Approaches (B) and (C) both depend on
one of these; without a licensed table there is no carbs number at all.

### Building our own ground-truth set

Public data cannot answer "how wrong are we on khobz", so a small, honest local set is unavoidable.
Synthetic/own-kitchen food only — no user photos, per this phase's constraints.

**Protocol**

1. **Weigh every component separately, raw and as served**, on a kitchen scale (0.1 g resolution),
   before plating. Post-hoc weighing of a mixed plate is not ground truth.
2. Record the composition-table row used for each component, **with its source and version**, so the
   table's own uncertainty is attributable later.
3. Photograph with a **fixed reference object in frame** (a standard-diameter plate, or a coin) and
   record the capture height and angle. Also capture one deliberately *bad* photo per dish — dim,
   oblique, partly eaten — because that is what real use looks like.
4. Record preparation details a photo cannot reveal: oil added, sugar in drinks, whether the sauce
   was thickened.
5. Store ground truth as a flat file in the repo; **photos stay out of version control.**

**Dish coverage register.** A table of dish → target n, actual n, and per-dish error, so coverage is
a visible property rather than an assumption. The honest output is "40 khobz photos, MAE 12 g" next
to "2 rfissa photos, error unknown" — never a single aggregate that hides the second row.

**Dishes that must be represented** (North African / Moroccan, not an exhaustive list):

- **Breads** — khobz (semolina round), batbout, harcha, msemen, baghrir, and commercial sliced bread
  for contrast. Bread is the highest-volume carb item and the hardest to judge by eye.
- **Staples** — couscous (plain, with vegetables, with tfaya), rice, pasta, bissara, loubia, lentils.
- **Mixed dishes** — tagine with potato, tagine with prunes (added sugar), rfissa, pastilla
  (sweet and savoury layers), tangia.
- **Soups** — harira (flour- and legume-thickened; carbs are largely invisible).
- **Sweet / pastry** — chebakia, briouat, sellou, dates.
- **Drinks** — mint tea at varying sugar levels, which is pure invisible carbohydrate.
- **Ramadan iftar pattern** — harira + chebakia + dates together, a distinct and high-carb
  combination that a per-dish evaluation will miss if only single dishes are tested.

### Acceptance thresholds — for a clinician to set

**I will not invent these numbers.** Proposing a "≤ 10 g MAE" target would be an engineering guess
dressed as a clinical standard. The protocol provides the measurements; someone with clinical
authority decides what is acceptable, and for whom.

| Parameter | Unit | Value | Set by | Notes for the decision |
|---|---|---|---|---|
| Max acceptable carb MAE | g | *open* | clinician | May differ by meal size |
| Max acceptable signed bias | g | *open* | clinician | Arguably stricter than MAE: bias compounds |
| Min interval coverage | % | *open* | clinician | Meaningless without the width cap below |
| Max acceptable interval width | g | *open* | clinician | Prevents coverage being gamed |
| Max share of meals with dose error > 1 U | % | *open* | clinician | Per ICR; a child's ICR is the binding case |
| Max share of meals with dose error > 2 U | % | *open* | clinician | Plausibly must be ~zero |
| Max P95 dose error | U | *open* | clinician | The tail, where harm lives |
| Min per-dish n before a dish is "covered" | count | *open* | clinician + statistician | Below this, show no estimate for that dish |
| **Min user edit rate** | % | *open* | usability + clinician | Below this, review is a rubber stamp (§2) |
| Max added time-to-complete vs manual | s | *open* | usability | If CV is slower *and* no better, it fails |

### Known hard cases

| Case | Why it is hard | Proposed handling (not a fix) |
|---|---|---|
| **Hidden carbs** — sauce thickened with flour, pastry filling, oil, sugar in drinks | Invisible in the image by definition. No model can recover them from pixels. | Explicit questions per dish class; widen the interval rather than guess; some dishes may be permanently `UNRECOGNIZED`. |
| **Mixed dishes** — tagine, rfissa, pastilla | Components are occluded and interleaved; a mask cannot separate what is under the sauce. | Recipe-level composition entries rather than per-ingredient inference; treat the dish as the unit. |
| **Bread and rice volume** | Bread's carb density is high, so small volume errors become large carb errors; rice mounds hide depth. | **Count- and household-measure entry, never visual estimation.** This is the clearest case for approach (C). |
| **Portion depth without a reference** | One RGB image has no scale. A deep bowl and a shallow plate look alike from above. | Require a reference object, or ask; refuse rather than assume. |
| **Partly eaten plates** | Ground truth is the amount *about to be eaten*, which is not what is visible. | Capture before eating; detect and refuse part-eaten plates if possible. |
| **Shared dishes** | A communal tagine is not one person's portion. | Ask what share; do not infer. |
| **Lighting and white balance** | Moroccan interiors, evening iftar, fluorescent kitchens. | Include bad photos in the ground-truth set; route to `TOO_DARK` rather than guessing. |

---

## 4. Privacy

### What a meal photo is

A photo of food is personal data once it is linked to a user (GDPR Art. 4(1); Law 09-08 equivalent).
In this app it is more than that:

- it is created **in order to compute an insulin dose**, so by context and purpose it is **health
  data** (GDPR Art. 9) in the same way `parameter_segments` is — the existence of the row reveals
  that the person is an insulin user;
- it carries **incidental personal data**: faces and bystanders at a family meal, a home interior,
  **EXIF GPS and device identifiers**;
- aggregated over time it reveals **eating patterns, fasting, religious observance** (Ramadan), and
  illness — the inference risk already flagged in [data-protection.md](data-protection.md) §6.

### On-device versus server

| | On-device | Server / hosted API |
|---|---|---|
| Transfer | None. No Law 09-08 cross-border question arises. | Photo leaves the device and likely the country; CNDP authorisation and a processor chain are engaged. |
| Breach surface | The device only. | Every hop, plus the vendor's retention and the vendor's sub-processors. |
| Model capability | Limited by phone compute. | Unconstrained. |
| Offline | Works. | Does not. |

**Recommendation: on-device, and treat "the photo leaves the device" as a decision requiring
explicit separate consent and a legal basis — not an implementation detail.** The privacy advantage
of on-device processing is the strongest argument for approach (B) or an on-device (C), and it may
outweigh an accuracy advantage from a hosted model.

### Do photos need to be stored at all?

**No, and the default should be not to.** The dose needs the *confirmed number*, not the picture.

Proposed default: **infer → confirm → discard.** Retain only the estimate, the model version, the
confirmed number, and (optionally) the photo's SHA-256 so a later report can be tied to an image the
user still holds. The schema is already shaped for this: `meals` stores a photo *reference*, never a
blob ([erd.md](erd.md)).

Photos would be retained **only** with separate, specific consent, and the consent table already
distinguishes the two reasons — `meal_photo_storage` (keeping the image) and `carb_model_training`
(using it to improve the model), both present since migration 0002. That separation was designed
before this plan existed and should be honoured rather than collapsed.

Regardless of storage: **strip EXIF — GPS above all — at capture**, before the image reaches
storage, a model, or a network call.

### Legal questions

Added to [data-protection.md](data-protection.md) as open items 16–21, for a lawyer. Not answered
here, and deliberately not guessed at.

---

## 5. Phased plan

Each phase has an exit criterion that can actually fail. A phase whose exit is "we built it" is not
a gate.

### Phase 0 — Measure the no-model baseline

Build the evaluation harness and the ground-truth set. Ship **no CV at all**: a structured dish
picker with count and household-measure entry.

**Exit criteria**
- ~~Harness computes every §3 metric from a flat ground-truth file, with per-dish breakdown.~~
  **Done** — [`tools/cv-eval/`](../tools/cv-eval/README.md).
- Ground-truth set meets the per-dish minimum (open parameter) for a first tranche of dishes,
  including at least the breads and two mixed dishes.
- Clinician has filled the §3 threshold table. **The project does not proceed past Phase 0 without
  this**, because there is otherwise nothing for Phase 1 to be measured against.
- Baseline carb and dose error for picker-only entry is published, with its tail.

### Phase 1 — Offline evaluation of candidates

Evaluate (A), (B) and (C) offline against held-out ground truth. No app integration. No user sees
anything.

**Exit criteria**
- At least one approach meets every clinician threshold on held-out data, **including the P95 tail
  and the per-ICR > 2 U share**, and not only in aggregate but for each dish class that passes the
  coverage minimum.
- Interval coverage met **with** the width cap.
- Signed bias within its threshold.
- A documented comparison against the Phase 0 baseline. **If no approach beats picker-only on dose
  error, the recommendation is to stop and ship the picker.** That must be a reportable outcome.

### Phase 2 — Shadow mode

CV runs in the app on real meals and its output is **logged and never displayed**. Compare the
estimate against what the user entered manually, with no opportunity for the estimate to influence
them.

**Exit criteria**
- Agreement characterised on real-use photos — which will be worse than the lab set, and the size of
  that gap is the finding.
- No regression in time-to-complete or completion rate.
- Failure modes catalogued from real photos; `CvReason` values exercised and shown to fire for the
  right reasons.
- Explicit consent flow for photo processing in place and exercised, even though nothing is shown.

### Phase 3 — Visible, reviewed, flagged

CV output shown as a suggestion, behind a feature flag and the consent from Phase 2. Range-first,
per-item, **no prefill**.

**Exit criteria**
- **Measured edit rate above the clinician/usability threshold** — evidence that users engage rather
  than accept. Below it, the feature is withdrawn, not tuned.
- Confirmed-carb error no worse than the Phase 0 manual baseline. CV must not make the *human's*
  final number worse — the obvious automation-bias failure, and the thing most likely to go wrong.
- No increase in large dose errors versus baseline.
- `UNRECOGNIZED` / `LOW_CONFIDENCE` fall back cleanly to manual, verified in the field.

### Final gate — before CV output appears on the same screen as a dose

All of the following must be true, and demonstrable to someone outside the team:

1. **A clinician has signed off** the threshold table *and* the measured results against it, in
   writing, naming the population it applies to (adult? paediatric? which ICR range?).
2. Every §3 metric is met on **held-out** data, including per-ICR dose error, the P95 tail, and the
   > 2 U share.
3. **Per-dish coverage is enforced at runtime**: a dish below the coverage minimum returns
   `UNRECOGNIZED` rather than an estimate. No extrapolating to unseen food.
4. **Edit-rate evidence shows review is real**, from Phase 3, in the field.
5. **The range is always shown with the estimate.** A point estimate never appears alone, anywhere.
6. **No prefill** of the carb field, verified by test, as the injection-dose field is today.
7. `CARBS_NOT_USER_CONFIRMED` remains the engine's gate and remains tested — CV has not acquired a
   path around it.
8. Legal items 16–21 in data-protection.md are **closed**, including the CNDP position on photo
   processing and any cross-border transfer.
9. The DPIA (open item 2) covers photo processing specifically.
10. A **kill switch**: CV can be disabled remotely or by the user without breaking the dosing flow,
    and the app has been shown to work with it off.
11. **Model version is recorded with every stored estimate** and an estimate can be reproduced from
    it — the same reproducibility contract the engine already meets (`cv_model_version` exists for
    this).
12. **A written rollback plan** for a model found to be biased after release, including how already
    stored estimates are flagged.

---

## Assumptions to review

1. **Users can estimate their own portions better than a model can.** This is the load-bearing
   assumption behind recommending (C), and it is *unverified*. Phase 0 tests it directly; if it is
   false, (C) collapses and (B) becomes the only privacy-preserving option.
2. **Household measures transfer across households.** "One ladle" assumes comparable ladles. Needs a
   calibration step or a photo-based reference.
3. **A Moroccan composition table can be licensed.** Verified to exist; licensing unverified. (B)
   and (C) both depend on it.
4. **On-device identification is good enough to be useful.** Unverified; depends on the dish
   catalogue size and phone compute.
5. **Edit rate is a valid proxy for genuine review.** It is the best available signal but it is
   imperfect — a user could edit mechanically. A usability reviewer should say whether it suffices.
6. **Carb counting is the right target at all.** Fat and protein affect glucose over longer horizons;
   this whole plan optimises carbohydrate because that is what the engine consumes. A clinician
   should confirm that is the right scope for a prototype.
7. **Photos need never be stored.** Recommended, but it forecloses retrospective model improvement;
   someone should decide whether that trade is acceptable.
8. **The ground-truth set can be built from own-kitchen food** without real user photos. Assumed,
   and it limits realism — see below.

## Open questions

- Which **exact** Creative Commons variant covers Nutrition5k? (BY vs BY-SA changes obligations.)
- Can the **Moroccan food composition table** and the **culinary recipes table** be licensed for
  commercial use, and at what cost?
- Who is the **clinician** setting the §3 thresholds, and what population do they cover?
- Is the target an adult, paediatric, or mixed population? The binding ICR case differs.
- Does a **vendor** hosted model's terms permit health-adjacent data at all?
- How many ground-truth samples per dish are statistically adequate?
- Should the dish catalogue be fixed (safer, limited) or extensible by users (broader, unvalidated)?
- Is there an existing **validated** Moroccan carb-counting resource that patients are already
  taught from? Aligning to it would matter more than model accuracy.

## What could not be determined without data

- **Any accuracy figure.** No model has been run, no dataset downloaded, no photo taken. Every
  number in §3 is a metric definition or a worked illustration — none is a result.
- **Whether CV beats manual entry on dose error.** The entire premise. Only Phase 1 answers it.
- **How much worse real-use photos are than lab photos.** Only Phase 2 answers it.
- **Real-world edit rates**, and therefore whether the anti-rubber-stamp design works at all.
- **On-device inference latency and model size** on target phones — no device testing has been done
  in this project at all.
- **Portion-estimation skill** of the actual user population.
- **Carb density variance of home-made Moroccan dishes**, which may be wide enough to dominate every
  other error source and make visual estimation futile for some dishes.
