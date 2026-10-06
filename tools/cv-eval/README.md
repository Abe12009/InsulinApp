# cv-eval — CV evaluation harness

**PROTOTYPE. Nothing here is validated for real dosing.** Synthetic data only. No model, no dataset,
no photographs.

This is the Phase 0 tooling from [`docs/cv-plan.md`](../../docs/cv-plan.md) §3: the measurement
apparatus, built **before** any model exists. Written in that order deliberately — a metric chosen
after seeing a model's output is a metric chosen to flatter it, and an acceptance threshold set after
seeing the score is not a threshold.

## What it does

Scores carbohydrate predictions against weighed ground truth and prints a Markdown report:

- **Carb error** — MAE, MAPE and **signed bias**, together. MAE hides direction, MAPE punishes small
  meals, and bias is the one that compounds across a day rather than cancelling.
- **Interval quality** — coverage **and** mean/P95/widest width, returned by one function so they
  cannot be reported apart. An interval of 0–400 g covers every meal and carries no information;
  coverage on its own would score it perfect.
- **Dose error** — carb error expressed in pen-dialable units **after rounding**, swept across carb
  ratios (default 5, 8, 12, 15 g/U) and both pen increments (0.5, 1.0 U), reporting mean, P95, and
  the share of meals above 1 U and above 2 U. The same 40 g carb error is 2.7 U at ICR 15 and 8 U at
  ICR 5, so one headline figure would hide the population most at risk.
- **Abstention** — counted, never scored as error. Declining to estimate is a correct answer (the app
  falls back to manual entry), so scoring it as a miss would punish honest refusal. But the abstention
  rate sits beside every metric, because a predictor that abstains on everything would otherwise score
  perfectly. Both failure directions are visible or neither is.
- **Per-dish coverage register** — counts per dish, and a per-dish error figure **only** at or above
  `MIN_SAMPLES_PER_DISH`. Below it the report prints `insufficient data (n=3, need 20)` — never a
  number, not even a parenthesised one, because a reader skims numbers and ignores caveats. Each dish
  also gets a dose-error row at one reference ratio, named in the heading.
- **Confidence intervals on every per-dish figure**, by the method that fits the figure. A bare MAE of
  12 g prints identically at n=20 and n=200; the interval is the only thing on the page that tells those
  apart. **MAE and signed bias** get a percentile bootstrap, resampled at the **meal** level and
  **seeded** so two runs of the report are byte-identical. **The threshold shares** get an **exact
  binomial (Clopper-Pearson)** interval, because a count of meals above a threshold is binomial and
  because a bootstrap cannot bound a count it never observed: with 0 of 25 meals above the threshold,
  every resample has zero events and the bootstrap interval is a useless `[0, 0]`. The exact method
  reasons about the rate instead and bounds it below **13.7 %** — on a safety threshold, the difference
  between no information and a real upper limit. Both methods use one shared `CONFIDENCE_LEVEL`, and
  every interval records which method produced it so the two adjacent columns can be told apart.
- **Two sample-size gates, not one.** `MIN_SAMPLES_PER_DISH` asks "can we say anything about this dish";
  the higher `MIN_SAMPLES_FOR_TAIL_CLAIM` asks "can we make a claim about its **tail**". Below the
  second, P95 prints `not reliable at this n (n=25, need 40)` rather than a number — nearest-rank P95
  over 20 samples is the 19th value, so it cannot see a one-in-twenty event and would print a
  reassuring figure precisely where it is blindest. **Max is never gated**: max is the worst error
  actually observed, a fact making no distributional claim, which is why one bad meal in twenty shows
  up in max and is silent in P95. The two are always read together.

The report **never says "pass"** and never fills a threshold. It reproduces the acceptance table
empty, with a "set by" column naming who owes each number.

## What it is not

**It is not a dosing engine, and it must not become one.** The only dose arithmetic in the package is
in [`cv_eval/rounding.py`](cv_eval/rounding.py): divide carbs by the ratio, round to the pen
increment, ties **down**. No correction, no insulin on board, no soft cap, no refusal gate. What that
module computes is not a dose — it is a **carbohydrate error expressed in insulin units**, which is
the only unit a clinician can judge a carb error in.

The rounding rule is **transcribed** from the engine README rather than imported from
`packages/dosing-engine/` — a product tool should not depend on a test fixture. Transcription risks
drift, so `tests/test_rounding.py` imports the engine's own Python reference and asserts the two agree
across a sweep of 2 × 2001 values. Drift is then a failing test instead of a discrepancy nobody
notices.

If you find yourself adding a second rule to `rounding.py`, that is the signal the harness is turning
into a second dosing engine. Don't.

## Layout

```
cv_eval/rounding.py      the one fenced piece of dose arithmetic
cv_eval/metrics.py       carb error, interval quality, dose error, abstention, the tail gate
cv_eval/intervals.py     the shared interval type, CONFIDENCE_LEVEL, and Clopper-Pearson (exact)
cv_eval/bootstrap.py     seeded percentile bootstrap; the only randomness in the project
cv_eval/coverage.py      per-dish register, the insufficient-data rule, per-dish dose error
cv_eval/groundtruth.py   loading and the typed objects the scorer works with
cv_eval/validate_ground_truth.py   every rule about a valid row, and the validator CLI
cv_eval/predictors.py    the Predictor protocol - no baseline ships, see below
cv_eval/report.py        Markdown report and the CLI
data/dishes.csv          controlled dish list, every row review_status=draft
data/*.example.csv       synthetic rows for the CLI smoke test
docs/collection-protocol.md   one page, read before the first photo
```

## Usage

```bash
uv run pytest -q
uv run python -m cv_eval \
  --ground-truth data/ground_truth.example.csv \
  --predictions data/predictions.example.csv \
  --out report.md
```

## Validating a ground-truth file

```bash
# --photos is optional; omit it to skip the file-existence check
uv run python -m cv_eval.validate_ground_truth \
  --ground-truth data/ground_truth.example.csv \
  --photos /path/to/photos
```

Reports **every** problem with its line number in one pass, and exits non-zero if any of them is an
error. That is the difference from `load_ground_truth`, which raises on the **first** error: the loader
is protecting the scoring path, the validator is helping the person who just spent a week weighing
meals. Both call the same rules — they live once, in `cv_eval/validate_ground_truth.py` — because two
copies would drift and this repository would then hold two definitions of a valid file.

**Errors** (exit 1) mean the file is not usable as ground truth: a weight that is not positive, a carb
figure with no source *or* no version, a dish outside `data/dishes.csv`, a `carbs_per_100g` above 100,
component weights that do not add up to the recorded plate total, one photo filename claimed by two
meals, a photo missing from the folder.

**Warnings** (exit 0) mean a human should look: implausible, not impossible. A plate over 1.5 kg, a
single component over 1 kg, `carbs_per_100g` above 95, a meal deriving over 250 g of carbohydrate, a
camera height outside 20–80 cm, a synthetic composition source, a component name repeated in one meal,
and a plate total left unrecorded. Warnings never fail the run — a validator that blocks on suspicion
teaches people to bypass it.

**Deliberately neither:** a `photo_quality` other than `good`. The protocol says keep the bad photos,
so flagging them would push collectors toward retaking them and overstate the accuracy the model can
expect. There is a test asserting this stays silent.

Two details worth knowing. The plate-total cross-check is **opt-in**: the recorded components are the
carb-bearing ones, so a plate holding unweighed broth or meat legitimately outweighs their sum — leave
`plate_total_g` blank there and take the warning. And photo existence is matched against a directory
**listing** with an exact string compare, not `Path.exists()`, because `exists()` is case-insensitive
on Windows and case-sensitive on Linux; a case-only difference gets its own error rather than passing
locally and failing in CI.

It cannot check whether the weights are **true**. A clean report means internally consistent and
schema-conformant, nothing more.

## Smoke evaluation: your own photographs through the real endpoint

Answers **"does the flow work"**, not "is the model accurate" — and the report is built to refuse the
second question at small n. Until this is run, `HttpVisionClient` has never executed and every claim
this project makes about the vision path is a claim about a fake.

```bash
# 1. See exactly what would be sent. Opens no socket, needs no key.
uv run python -m cv_eval.smoke.run --dry-run   --photos ~/meals --manifest ~/meals/manifest.csv --out-dir ~/runs/today --icr 10

# 2. For real. Refuses without the confirmation flag, so no accidental call is possible.
uv run python -m cv_eval.smoke.run --i-have-the-key-set   --photos ~/meals --manifest ~/meals/manifest.csv --out-dir ~/runs/today --icr 10

# 3. Score it.
uv run python -m cv_eval.smoke.score --ground-truth ~/meals/ground-truth.csv --run-dir ~/runs/today
```

The manifest is two columns, `meal_id,photo_filename`: a file called `IMG_4821.jpg` says nothing about
which meal it is, so the mapping is stated rather than guessed.

### Two output files, because there are two questions

`run-log.csv` has a row per **photograph** — latency, HTTP status, whether the body passed contract
validation and **why not if it failed**, the range, the central estimate, and a SHA-256 prefix.
`predictions.csv` is written in exactly `PREDICTION_COLUMNS`, so **the existing scorer consumes it with
no new metric code**: MAE, signed bias, MAPE, coverage with width, the dose-error sweep after pen
rounding, and the per-dish register are all the ones already tested.

### The reliability half is the part a smoke run can answer

Validation-failure rate, timeout rate, HTTP and transport error rates, and the abstention rate —
each with an **exact binomial interval**, because a count of zero from eight photographs is an upper
bound and not a result. `0/8` reports `0.0 %` with a CI of `0.0 – 36.9 %`: the flow has not been shown
to work, it has been shown not to have failed yet. A declined estimate is reported **separately and is
not a failure** — an honest refusal routes to manual entry, which is the design working.

Latency P95 obeys the same tail gate as every other P95 here. The slowest observed wait is not gated:
it is a fact, not an estimate.

### It refuses to conclude

Below `MIN_SAMPLES_PER_DISH` scored meals the report opens with **INSUFFICIENT DATA** and labels the
accuracy numbers diagnostics rather than findings. They are still printed, because a blank page cannot
show whether the pipeline produces sane numbers at all. Ground-truth **errors block scoring** (via
`validate_ground_truth`); warnings do not.

That threshold is `MIN_SAMPLES_PER_DISH` reused, not a fourth invented placeholder — and the reuse is
arguably wrong in an interesting direction: 20 samples of one dish supports more than 20 spread across
twelve, so the overall gate should probably be **higher**. Assumption 1, for a statistician.

### Nothing lands in git

Photos and run outputs are gitignored, the defaults put both outside the repository, and the runner
never copies a photograph anywhere. `tests/test_smoke.py` asks `git check-ignore` directly rather than
re-implementing the matching.

## Ground truth format

**One row per weighed component**, not per dish, because the protocol weighs components before
plating; a dish's truth is the sum. Oil and sugar are logged as components even at 0 g of carbs —
that is how hidden carbs become data rather than anecdote. `carbs_g` is **derived** by the loader from
grams × density × portion fraction and is never read from the file, so the figure and its inputs
cannot drift apart. `composition_source` and `composition_version` are required on every row: a carb
figure with no provenance is refused.

`photo_filename` is a **reference only**. No image enters this repository.

See [`docs/collection-protocol.md`](docs/collection-protocol.md).

## No baseline ships

The "structured picker with household portions" baseline from cv-plan §3 needs a licensed food
composition table, which this project does not have (the Moroccan tables are paywalled with unknown
commercial terms). The `Predictor` protocol is the deliverable; a stub would put something in the
repository that looks like a baseline and is not one. The synthetic predictors used to test the
metrics live in `tests/`, where nobody will mistake them for a model.

A predictions CSV path exists alongside the in-process protocol so a future model in any language is
scored by exactly this code.

## Testing

Synthetic predictions only — every fixture is hand-calculable, and no photograph or dataset is
involved anywhere. Beyond the behaviour tests, `tests/test_mutation.py` applies the same discipline as
`packages/dosing-engine/differential/`: for each metric it writes the **plausible bug** — MAE without
`abs` (which becomes bias), bias *with* `abs` (which becomes MAE), coverage with exclusive bounds,
dose error without rounding, P95 as the maximum — and asserts the mutant produces a **different**
number on the fixtures. A green suite proves the code does what the tests say; the mutation check is
what proves the tests would notice if it did not.

## Assumptions, for clinician or dietitian review

Everything below was decided by an engineer so the code could run. None of it is a clinical claim.

| # | Assumption | Who should set it |
|---|---|---|
| 1 | `MIN_SAMPLES_PER_DISH = 20` before any per-dish figure is reported | clinician + statistician |
| 2 | Dose-error thresholds of **1 U** and **2 U** as the reported shares | clinician |
| 3 | Carb ratios **5 / 8 / 12 / 15 g/U** as the sweep covering the plausible range | clinician |
| 4 | Pen increments **0.5 and 1.0 U** are the only ones that exist | — (matches the engine) |
| 5 | **P95** as the tail statistic, by **nearest rank** (not numpy's interpolation) | statistician |
| 6 | Zero-carb meals are **excluded** from MAPE and counted, not treated as 0 % error | statistician |
| 7 | Interval bounds are **inclusive** for coverage | statistician |
| 8 | Bias is signed **predicted − true**, so positive means overdose | — (convention, stated) |
| 9 | The 27-dish list in `data/dishes.csv`, its names, and its categories | dietitian |
| 10 | The `hidden_carb_risk` rating per dish | dietitian |
| 11 | `portion_entry_mode` per dish — in particular that **bread is counted, never visually estimated** | dietitian + clinician |
| 12 | `carbs_per_100g` must be 0–100 and `grams_as_served` > 0 as validation bounds | dietitian |
| 13 | `photo_quality` categories (`good`/`dim`/`oblique`/`occluded`/`blurry`) | usability |
| 14 | Weighing **before plating** as the ground-truth method | dietitian |
| 15 | A fixed reference object in frame as the scale source | engineer (testable) |
| 16 | Every acceptance threshold in the report's final table is **unset** | clinician |
| 17 | Plate-total tolerance: the larger of **5 g** and **2 %** of the component sum | protocol owner |
| 18 | A plate over **1.5 kg**, or one component over **1 kg**, is implausible | dietitian |
| 19 | A single meal over **250 g** of carbohydrate is implausible | dietitian + clinician |
| 20 | `carbs_per_100g` above **95** is suspicious (above 100 is an error) | dietitian |
| 21 | Camera height outside **20–80 cm** is implausible | usability |
| 22 | The plate-total check is valid only against **as-served** weights, and only when every component on the plate has a row | dietitian |
| 23 | A blank `component_name` is an error — a weighed row that does not say what was weighed cannot be audited | dietitian |
| 24 | Implausible values **warn** rather than block, so the run still completes | protocol owner |
| 25 | `MIN_SAMPLES_FOR_TAIL_CLAIM = 40` before a P95 is printed at all | statistician |
| 26 | `BOOTSTRAP_RESAMPLES = 2000` for the MAE and bias intervals | statistician |
| 27 | `CONFIDENCE_LEVEL = 0.95`, one level shared by both interval methods | statistician + clinician |
| 28 | A **percentile** bootstrap rather than BCa or studentised, for MAE and bias | statistician |
| 29 | Resampling at the **meal** level as the unit of independence | statistician |
| 30 | The per-dish dose table fixes **ICR 12 g/U with a 0.5 U pen step** rather than sweeping | clinician |
| 31 | Max is reported at any n; only P95 is gated | statistician |
| 32 | **Clopper-Pearson** (exact) for the threshold shares, rather than Wilson or Agresti-Coull | statistician |
| 33 | Accepting Clopper-Pearson's **conservatism** as the right error for a safety threshold | statistician + clinician |

Rows 9–11, 14 and 18–23 are the dietitian's; 1–3, 16 and 30 are the clinician's; 17 and 24 belong to
whoever owns the collection protocol; 25–29 and 31–33 are the statistician's. Until rows 1 and 16 are
answered, this harness can say what a predictor's error **is**, but nothing about whether it is
**acceptable**.

### For the statistician: the two methods err in opposite directions

Both facts are measured by the test suite, not asserted by an engineer, and both are worth seeing rather
than discovering.

**The bootstrap (MAE, bias) under-covers on skewed data.** `tests/test_bootstrap.py` measures a nominal
95 % percentile interval covering **0.950** on a symmetric distribution but only **0.908** at n=40 on a
skewed one (0.925 at n=200). Carb errors are skewed — many small ones and a few catastrophic meals — so
those intervals are, if anything, slightly optimistic.

**Clopper-Pearson (the shares) over-covers.** `tests/test_intervals.py` computes exact coverage by
summing the binomial probability of every outcome whose interval contains the true rate, and confirms it
is at or above nominal at every rate tested — markedly so at a low rate (**above 0.98** at p = 0.02,
n = 40), because the binomial is discrete and an exact interval must cover conservatively at every p.
Those intervals are therefore wider than strictly necessary.

That asymmetry was accepted deliberately: for a safety threshold, an interval that is too wide tells you
less than you could know, while one that is too narrow tells you something false. But it is a judgement
call, and a statistician may prefer Wilson or Agresti-Coull for the shares (narrower, better centred,
approximate) and a BCa bootstrap or a higher `CONFIDENCE_LEVEL` for MAE. Rows 27, 28, 32 and 33.

**Why the shares changed method at all.** They used to carry a bootstrap interval, and on the case that
matters most it failed: with 0 of 25 meals above a threshold, every resample contains zero events, so the
interval was `[0, 0]` and the report had to print "unbounded: the resamples never varied". A bootstrap
cannot bound an event it never observed. The exact interval bounds that rate below **13.7 %**, which is
the whole point of reporting it.

`BOOTSTRAP_SEED` is not in the table because its **value** means nothing; its fixity is the point. An
unseeded bootstrap publishes a different interval every run, and a figure that moves when nothing
changed cannot be reviewed.
