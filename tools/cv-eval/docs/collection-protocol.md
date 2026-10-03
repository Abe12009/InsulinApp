# Ground-truth collection protocol

**One page. Read it before the first photo, not after.**

PROTOTYPE, synthetic data only. No photograph taken under this protocol has been collected yet, and
no image file belongs in this repository — the CSV references filenames, nothing more.

## Why weigh components, not plates

A plated dish cannot be decomposed after the fact. Once couscous, vegetables, broth and oil are in
one bowl, no amount of care recovers how much semolina went in. So each component is weighed **before
plating** and recorded as its own CSV row; the dish total is the sum. Oil and sugar get rows even when
they contribute 0 g of carbohydrate, because the point of this dataset is to make invisible
ingredients visible in the data.

## Per meal

1. **Zero the scale, weigh each component raw-as-served**, in grams, before it goes on the plate.
   Record `component_name` and `grams_as_served`. One row per component.
2. **Look up `carbs_per_100g`** in a food composition table and record **which table and which
   version** (`composition_source`, `composition_version`) on every row. Two ingredients may come
   from two different tables in the same meal; that is fine, as long as each row says so. A carb
   figure with no provenance is not ground truth and the loader refuses it.
3. **Place the reference object in frame** — the same object every time, named in `reference_object`
   (e.g. `plate_24cm`, `bowl_14cm`, `glass_120ml`). Scale is the single largest source of volume
   error and the reference object is the only thing that fixes it. A photo without one is unusable.
4. **Photograph from a measured height**, recorded in `capture_height_cm`, at roughly 45° — one frame,
   plate untouched, `plate_state=before_eating`.
5. **Name the photo `<meal_id>.jpg`** and store it **outside this repository**. Put the filename in
   `photo_filename`.
6. **Pick `dish_id` from `data/dishes.csv`.** If the dish is not on the list, stop and add it to the
   list first (as a `draft` row) rather than forcing a near-miss. A wrong `dish_id` is worse than a
   missing dish: it corrupts the per-dish register silently.
7. **Rate the photo honestly** in `photo_quality` (`good` / `dim` / `oblique` / `occluded` /
   `blurry`). Do not retake a bad photo to improve the dataset — bad photos are how real users take
   photos, and an evaluation set of only good ones overstates accuracy. Record it and keep it.
8. **Shared dish?** Weigh the whole dish, record the full component weights, and set
   `portion_fraction` to the share actually served (e.g. `0.25`). Never estimate the share after
   serving.
9. **Weigh the plated dish and record `plate_total_g`** — *only* if every component on the plate has
   a row above. This is the arithmetic cross-check that catches a transcription slip: the validator
   compares it against the sum of the component weights and refuses the meal if they disagree.

   **If anything on the plate was not weighed — broth, meat, water in a glass of tea — leave
   `plate_total_g` blank.** A total that includes unweighed food will not match the sum, and forcing a
   number to silence the warning destroys the only check there is. Blank earns a warning saying the
   cross-check was skipped, which is the honest outcome.

   The check only works because step 1 weighs components **as served** (after cooking, before
   plating). Against raw weights it would fire on every cooked dish through water loss.
10. Record `collected_at`, `collector`, and anything odd in `notes`.

## Check the file before you trust it

```bash
cd tools/cv-eval
uv run python -m cv_eval.validate_ground_truth --ground-truth <your.csv> --photos <your photo folder>
```

Every problem, with its line number, in one pass. **Errors** mean the file is not usable as ground
truth and the command exits non-zero. **Warnings** mean a human should look — implausible, not
impossible — and do not block anything. Run it before handing the file to anyone, and again after
every edit.

It cannot tell you whether the weights are **true**. Nothing can. A clean report means the file is
internally consistent, not that the scale was read correctly.

## Rules that are not negotiable

- **No photograph of a person, no face, no identifying background.** Plate and table surface only.
- **No photograph of a real patient's meal** unless written consent exists for its specific use, and
  the open questions in `docs/data-protection.md` have been answered by a lawyer first. For Phase 0
  this means: cook the meal yourself.
- **Never back-fill a weight from memory.** A missing weight means the meal is discarded. An invented
  one poisons every metric computed from it, invisibly and permanently.
- **Never compute `carbs_g` by hand into the file.** The loader derives it from grams × density ×
  fraction, so the number and its inputs cannot drift apart.

## Target counts

Per dish: at least `MIN_SAMPLES_PER_DISH` (`cv_eval/coverage.py`). **That constant is a placeholder an
engineer invented so the code would run** — it is not a statistical or clinical claim. A clinician or
statistician sets the real figure; until they do, every per-dish number this harness prints is
provisional. Below the threshold the register prints `insufficient data`, never a number.

Spread across: different cooks, different households, different lighting, and both `good` and poor
photo quality. A dataset collected by one person in one kitchen measures that kitchen.

## Open for a dietitian

`data/dishes.csv` is a **draft written by an engineer** (every row `review_status=draft`). It needs a
dietitian familiar with Moroccan home cooking to correct the list, the `hidden_carb_risk` column, and
the `portion_entry_mode` column. See the assumptions list in `README.md`.
