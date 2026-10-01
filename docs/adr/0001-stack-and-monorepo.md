# ADR 0001 - Stack and monorepo layout

- **Status:** accepted
- **Date:** 2026-10-01

## Context

InsuliScan AI needs a camera-driven mobile client, a server for sync and (eventually) the
meal-recognition model, and a dose calculator. The dose calculator is the only part where a
defect can hurt someone, so it must be isolatable, reviewable and testable on its own.

## Decision

A single repository with npm workspaces:

```
packages/dosing-engine   pure TypeScript, no dependencies, no I/O
apps/mobile              React Native + TypeScript via Expo
apps/api                 FastAPI + PostgreSQL
```

- **Expo / React Native** - one TypeScript codebase for iOS and Android, and the same
  language as the dosing engine, so the engine is consumed directly with no FFI or
  serialisation boundary to get wrong.
- **FastAPI + PostgreSQL** - the backend's job is sync, history and (later) model serving.
  Python is where the ML work will live; FastAPI gives typed request models for free.
- **npm workspaces, not a build tool** - no Nx, no Turborepo, no Lerna. Three packages do
  not need a build orchestrator. Add one when `npm run test` across workspaces is actually
  too slow, not before.
- **`apps/*` are not scaffolded until they are built.** An empty Expo app committed "for
  later" is a maintenance liability that drifts out of date and gets copied by habit.
- The engine is published as TypeScript source (`main: ./src/index.ts`) and transpiled by the
  consumer's bundler. No build step, no `dist/`, no stale artefact to debug. If a non-bundled
  consumer ever needs it (Node without a loader, another language), add a build then.

## Consequences

- Positive: the engine can be reviewed, tested and signed off with zero infrastructure. A
  clinical reviewer reads one package.
- Positive: no cross-language duplication of dosing logic.
- Negative: two toolchains (npm + Python) in one repo; CI needs both once the API exists.
- Negative: shipping TS source means consumers must transpile it. Expo/Metro and Vitest both
  do. A plain `node` consumer would need a loader or a build step added.
