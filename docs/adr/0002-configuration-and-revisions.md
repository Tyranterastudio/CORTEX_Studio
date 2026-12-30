# ADR-0002: One typed configuration, saved as immutable revisions

**Status:** Accepted
**Date:** 2026-12-25
**Deciders:** Claude

## Context

A harness has to be serialisable, reproducible, comparable and, later, deployable by version.
The product specification suggests separate entities for prompts, routing rules, tools, policies and so on.

## Options considered

**A. A table for each module.** Queries inside a module are easy. Reproducing a past state means
versioning a dozen tables together, and every new field is a migration.

**B. One JSON document, versioned as a whole.** A revision is one row, so reproducing, comparing,
exporting and restoring are simple. The database cannot check what is inside.

**C. An event log of edits.** Complete history, at the cost of replaying it for every read.

## Decision

Option B, with the weakness closed in code: the document is a strict Pydantic model that rejects
unknown keys, fills every default before storage, and carries a `schema_version`. Each save appends a
row with a content hash. A trigger rejects updates and direct deletes.

Saves use optimistic locking on the revision number. Restoring copies an old configuration into a new
revision, so history is never rewritten.

## Consequences

- A run can record one revision number and be reproduced exactly.
- Old revisions must stay readable: a new `schema_version` needs an upgrade step in `load_config`.
- Questions across harnesses, such as "which ones use this tool", need a JSON index or a side table.
- Each save stores the full document. Requests are capped at 1 MB, which bounds the growth.
- Tools and prompts shared between harnesses will need versioned entities of their own, referenced by
  exact version.
