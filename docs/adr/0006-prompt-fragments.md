# ADR-0006: Harnesses keep a copy of a shared fragment

**Status:** Accepted
**Date:** 2026-12-28
**Deciders:** Claude

## Context

Several harnesses need the same prompt text, such as a refund policy. Changing it in one place should
be possible, but a revision that is in production must not change because someone edited a shared text.

## Options considered

**A. Refer to the latest text.** One edit reaches every harness at once, released ones too, without an
evaluation. A revision no longer says what was sent.

**B. Refer to a fragment and a revision number.** Safe, but reading a configuration takes further
lookups. Previews, runs, comparisons and exports would all need them, and an export would be incomplete.

**C. Keep a copy, with the name and revision it came from.** A configuration stays complete by itself.
The text is stored more than once, and a copy could claim to be something it is not.

## Decision

Option C, with the weakness closed on the server: saving compares every copy with the original and
refuses one that differs. Fragment revisions are immutable, enforced by the same trigger as others.

- A prompt says `{{> name}}`. A name cannot be changed, because prompts hold it.
- The Builder shows when a newer revision is out and what changed. Taking it is an edit like any other,
  so it becomes a new revision of the harness, and release bars apply to it.
- A fragment can use variables, which each harness declares. It cannot use other fragments, so there are
  no loops and what a prompt says can be seen in one step.
- Prompts can use fragments 50 times in all, which bounds how far a small request can grow.
- Whoever may edit harnesses may edit fragments. Archiving hides one from harnesses that do not have it.

## Consequences

- One urgent change to ten harnesses takes ten updates. The fragment's page lists which are behind.
- A harness exported to another workspace is refused there until the same fragments exist.
