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
  number, not even a parenthesised one, because a reader skims numbers and ignores caveats.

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
cv_eval/metrics.py       carb error, interval quality, dose error, abstention
cv_eval/coverage.py      per-dish register and the insufficient-data rule
cv_eval/groundtruth.py   CSV schemas and validation that refuses rather than guesses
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

Rows 9–11 and 14 are the dietitian's; 1–3 and 16 are the clinician's. Until rows 1 and 16 are
answered, this harness can say what a predictor's error **is**, but nothing about whether it is
**acceptable**.
