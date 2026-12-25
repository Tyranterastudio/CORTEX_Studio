# ADR-0001: FastAPI, Postgres and React in one deployable service

**Status:** Accepted
**Date:** 2026-12-25
**Deciders:** Vishva (starting the foundation in this repository), Claude (stack)

## Context

The repository was empty, so there was no stack to follow. The Studio needs strict runtime
validation of a large configuration, long-lived streaming model calls later on, evaluation jobs,
strong tenant isolation, and an interface closer to an editor than to a website.

## Options considered

| | A. FastAPI + React | B. Next.js, all TypeScript | C. Services per domain |
|---|---|---|---|
| Complexity | Medium: two languages | Low: one language | High |
| Configuration contract | Pydantic gives validation and JSON Schema from one definition | Zod is comparable | Shared contracts to version |
| AI and evaluation ecosystem | Strongest | Thinner | Depends |
| Long-running execution | Natural in an ASGI process or worker | Awkward on serverless hosts | Natural |
| Operating cost | One service, one database | One service, one database | Many |

## Decision

Option A, as a modular monolith. TypeScript types are generated from the OpenAPI document, which
removes most of the cost of having two languages. The API serves the built frontend, so there is one
origin and cookies stay simple.

## Consequences

- The configuration has one definition, used by the API, the editor and the future runtime.
- Contributors need both Python and Node installed.
- Generated types can go stale, so CI regenerates them and fails on a difference.
- Revisit when evaluation or execution load needs to scale apart from the API. The first step is a
  worker process from the same codebase, not a new service.
