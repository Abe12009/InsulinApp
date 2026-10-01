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
packages/dosing-engine    pure TypeScript dose calculator  <-- the only thing built so far
apps/mobile               React Native + Expo (not built yet)
apps/api                  FastAPI + PostgreSQL (not built yet)
docs/adr                  architecture decision records
docs/traceability.md       safety rule -> proving test
```

`apps/*` do not exist yet. They are created when they are built, not before.

## Build and test

```bash
npm install
npm run typecheck
npm run coverage    # 100% branch coverage on the dosing engine is enforced; CI fails below it
```

## Documents

- [packages/dosing-engine/README.md](packages/dosing-engine/README.md) - formulas, safety
  rules, and **every assumption a clinician needs to review**
- [docs/adr/0001](docs/adr/0001-stack-and-monorepo.md) - stack and monorepo layout
- [docs/adr/0002](docs/adr/0002-on-device-dosing-engine.md) - on-device engine, gate order,
  IOB policy
- [docs/adr/0003](docs/adr/0003-decimal-and-rounding.md) - number handling and rounding
- [docs/traceability.md](docs/traceability.md) - which test proves which safety rule
