# ADR-0004: Releases as an append-only history of two stages

**Status:** Accepted
**Date:** 2026-12-28
**Deciders:** Claude

## Context

An application needs a stable name for "the revision that is live", and a bad revision must be kept
from it. Every saved revision is already immutable, so registering one is not a separate step.

## Options considered

**A. A state on each revision** (candidate, staging, production). It reads like the lifecycle in
the specification, but two revisions could both claim production, and moving a state would change an immutable
row.

**B. A pointer per stage, with a history beside it.** Fast to read, but the two can disagree.

**C. Only the history.** The latest entry for a stage is what it runs. Reading it is one lookup on the history.

## Decision

Option C, with two stages.

- Production takes only what is in staging, so what goes live is what was tried.
- The revision's own release bars decide, on its latest finished evaluation of each test set.
  Regressions are measured against the last revision production ran. Emptying production first does
  not avoid that.
- Rollback goes only to a revision production has run, and skips the bars. During an incident,
  waiting for an evaluation costs more than it protects. The revision still has to be able to run.
- Staging and production have separate permissions.

## Consequences

- An application that names a stage follows the next release without a change on its side.
- Bars are part of the revision, so its author can lower them. The page and the comparison of
  revisions show that. Bars set for a whole workspace would close it.
- More stages would need only new names, not a new table.
