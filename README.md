# InsuliScan AI

> ## DO NOT USE THIS TO DOSE INSULIN
>
> **This is an unvalidated development prototype.** It is not a medical device. It has not
> been clinically validated, reviewed by a clinician, or tested on real patients, and it is
> not registered with any regulator. All data in this repository is **synthetic**.
>
> Insulin is a high-alert medication. A dosing error can cause severe hypoglycaemia, seizure,
> coma or death. **Nothing in this repository may be used to make a real dosing decision for
> any person.** Use your meter, your pen and the plan agreed with your clinician.

Prototype of an insulin-pen companion app: photo of a meal -> carb estimate -> **the user
confirms the carbs** -> safety-checked bolus suggestion.

## Design rule that shapes everything

**The machine-learning output never reaches the dose calculation.** The ML stage produces a
carb estimate, a human confirms or edits it, and only the confirmed number is passed to the
dosing engine. The engine is a pure function with no I/O, no network, no randomness and no
clock reads: same inputs, same output, forever. It refuses to calculate at all if the carbs
are not flagged as user-confirmed.

The dosing engine runs **on the device**, so it works offline and the backend never computes
a dose. See [docs/adr/0002](docs/adr/0002-on-device-dosing-engine.md).

## Layout

```
packages/dosing-engine    pure TypeScript dose calculator (on-device)
apps/api                  PostgreSQL schema + migrations (no endpoints yet)
apps/mobile               React Native + Expo prototype app
docs/adr                  architecture decision records
docs/traceability.md      safety rule -> proving test
docs/erd.md               database ER diagram
docs/data-protection.md   health data, retention, erasure, 09-08 + GDPR
docs/regulatory           intended use, hazard analysis, lifecycle gaps
tools/cv-eval             CV evaluation harness (metrics only, no model)
```

**One thing now leaves the device.** If the photo flow is enabled, a meal photograph is sent to
`apps/api`, which forwards it to a hosted vision model and returns a carbohydrate *estimate*. EXIF and
GPS are stripped twice - on the device before upload, and again on the server before forwarding - the
photo is never stored, and only the estimate is logged. Everything else is still local, and the
endpoint refuses to run without `VISION_DEMO_ACK=own-photos-only`, because
[docs/data-protection.md](docs/data-protection.md) items 16-18 are open questions for a lawyer. The
estimate never reaches the dosing engine: the only carbohydrate figure that does is one the user
typed.

## Build and test

```bash
npm install
npm run typecheck
npm run coverage    # 100% branch coverage on the dosing engine is enforced; CI fails below it

cd apps/mobile      # the app
npm run typecheck && npm run lint && npm test

cd ../api            # schema + migrations; needs a real PostgreSQL
uv sync
uv run pytest -q    # applies the migrations to a throwaway database
```

## Documents

- [packages/dosing-engine/README.md](packages/dosing-engine/README.md) - formulas, safety
  rules, and **every assumption a clinician needs to review**
- [docs/adr/0001](docs/adr/0001-stack-and-monorepo.md) - stack and monorepo layout
- [docs/adr/0002](docs/adr/0002-on-device-dosing-engine.md) - on-device engine, gate order,
  IOB policy
- [docs/adr/0003](docs/adr/0003-decimal-and-rounding.md) - number handling and rounding
- [docs/traceability.md](docs/traceability.md) - which test proves which safety rule
- [apps/mobile/README.md](apps/mobile/README.md) - the app, its input guards and its time handling
- [apps/api/README.md](apps/api/README.md) - the database schema, and its gotchas
- [docs/erd.md](docs/erd.md) - ER diagram
- [docs/data-protection.md](docs/data-protection.md) - **health-data handling and its open questions**
- [docs/regulatory/](docs/regulatory/) - **what this would have to become before anyone uses it**:
  draft [intended use](docs/regulatory/intended-use.md) (two variants),
  a [hazard analysis](docs/regulatory/risk-matrix.md) with severity and probability left for a
  clinician, an [IEC 62304 self-assessment](docs/regulatory/software-lifecycle.md), and the ordered
  [gap list](docs/regulatory/gaps.md). All four are developer drafts for specialists to correct.
- [docs/adr/0004](docs/adr/0004-append-only-and-versioned-parameters.md) - append-only events,
  versioned parameters
