# ADR-0005: Access keys for one stage of one harness

**Status:** Accepted
**Date:** 2026-12-28
**Deciders:** Claude

## Context

Applications have to run a released harness without a person signing in. Keys leak, so what one opens
matters more than how it is made.

## Options considered

**A. A key per workspace, with scopes.** One key for everything, which is what most platforms offer.
A leaked one opens every harness, and each route has to check scopes.

**B. A key per harness and stage.** An application with three harnesses holds three keys. A leaked one
runs one stage of one harness.

**C. Signed tokens (JWTs).** No database lookup, but a token cannot be revoked before it expires.

## Decision

Option B, on a route of its own that accepts nothing else.

- 256 random bits after `tyr_`, stored as a SHA-256 hash and shown once. A slow hash protects guessable
  passwords and would add nothing here.
- The stage comes from the key and not from the request, so a staging key cannot reach production.
- Whoever may release to a stage may make and revoke its keys.
- A run belongs to a person or to a key, never to both, which the database enforces.
- The default answer is one JSON object, since most callers want that. Streaming is asked for.

## Consequences

- Managing harnesses through the API still needs a session. That would take keys of another kind.
- The route has the harness in its address, so broader keys could be added without changing it.
