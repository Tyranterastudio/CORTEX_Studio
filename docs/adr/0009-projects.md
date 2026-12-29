# ADR-0009: Projects narrow or widen what a role allows, and one place decides

**Status:** Accepted
**Date:** 2026-12-29
**Deciders:** Claude

## Context

Everyone in a workspace sees every harness, and their role is the same for all of them. The specification
asks for access per project. Two needs are behind it: keep some harnesses to a few people, and let someone
do more, or less, in one part of the work.

## Options considered

**A. A workspace per project.** Exists already and separates completely. But API keys, fragments, budgets and
members would have to be set up again in each one.

**B. Access lists per harness.** The finest, and nobody could say any more who can see what.

**C. Projects as groups of harnesses, with members who have a role there.**

**D. Projects as a level that everything lives in, so that keys and fragments belong to one too.** Cleaner in the
long run, but it changes every table and address, for something that a workspace offers today.

## Decision

Option C.

- **A harness is in one project or in none.** In none, everything is as it was, so nothing changes for
  existing harnesses.
- **A role in the project counts instead of the role in the workspace**, whether it allows more or less.
- **Someone without a role in the project** keeps their workspace role there if the project is open. If it is
  private, its harnesses do not exist for them: they get the same 404 as for a harness that was never there.
- **Owners and admins of the workspace can do everything in every project.** They manage it, so keeping them out would
  only look safe. Roles in a project are developer, evaluator, operator and viewer.
- **Only owners and admins create projects, choose their members and move harnesses**, since moving one
  changes who can see it.
- **A project that still has harnesses cannot be deleted.** Its private harnesses would become visible to all.

**One query decides**, `harness_roles()` in `identity/access.py`. `require` uses it for every route with a harness
in its address, so a new route is covered by itself. Lists, reviews and "used by" use the same query.

## Consequences

- API keys, fragments, the review channel and the audit log still belong to the workspace. A developer in one
  project can use the workspace's stored keys in its tools, as developers of the workspace can.
- Notices about reviews name the harness, also a private one, in the workspace's channel.
- An access key of an application works on its harness as before, whoever may see the harness.
- If keys have to be kept to a project, the project becomes part of their table. That is the way to D.
