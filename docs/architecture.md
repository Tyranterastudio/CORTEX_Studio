# Architecture

## Audit (Phase 0)

The audit on 25 December 2026 found the repository empty: no commits, branches, application code,
design system, database or provider integrations. No other Tyrantera code was visible from the
GitHub account. The owner confirmed that this repository is where the foundation starts.

So Phase 1 had nothing to reuse, and also built what the Studio depends on: sign-in, workspaces,
roles, an audit log, a design language and a deployment path.

## Shape

One deployable service and one Postgres database. The backend is a modular monolith: each package
owns its tables, rules and routes, so one can be split out later if load calls for it.

```
Browser ── React app ──► FastAPI service ──► Postgres
                          │
                          ├─ core       settings, errors, request guard, logging
                          ├─ identity   accounts, sessions, workspaces, roles
                          ├─ audit      append-only event log
                          └─ harness
                             ├─ domain  configuration, validation, diff, pipeline, models, prompts, budget (no I/O)
                             ├─ service transactions and persistence
                             └─ api     HTTP only
```

`harness/domain` imports nothing from the web or database layers. The Phase 3 runtime will use the
same configuration model and validation, so the editor and the executor cannot disagree.

## How a save works

1. The Builder keeps a draft in the browser and sends it to `POST /v1/harness-config/validate` as
   you type. The frontend holds no configuration rules of its own.
2. Saving sends the whole configuration with the revision it started from.
3. The server checks the role, locks the harness row, and compares that revision with the latest.
   If someone saved in between, it answers `409 revision_conflict` and changes nothing.
4. Otherwise it appends an immutable revision and an audit event in one transaction.

Structural errors, such as a negative limit, are refused. Semantic errors, such as a missing model,
are saved and reported, because a draft has to be allowed to be unfinished.

## Data

| Table | Holds | Notes |
|---|---|---|
| `users`, `user_sessions`, `login_failures` | Accounts and sign-in | Argon2id passwords; only a hash of each session token |
| `workspaces`, `memberships` | Tenants and roles | At least one owner, enforced under a lock |
| `harnesses` | Name, latest revision number, archive state | |
| `harness_revisions` | One full configuration per save | Append-only by database trigger |
| `audit_events` | Who did what | Append-only by database trigger; never holds configuration content |

A composite foreign key ties each revision to its harness's workspace, so a revision cannot belong
to a different tenant than its harness.

## Errors

Every failure has the same body. `code` is stable; `message` is for people.

```json
{ "error": { "code": "revision_conflict", "message": "…", "details": { "head_revision": 5 } } }
```

## Known limits

- **Nothing executes.** Tools, guardrails, retries, limits and release bars are stored and validated
  but not enforced until Phase 3 and later.
- **The model registry is a hand-checked list, not a live lookup**, and covers Anthropic only. Other
  models are reported as unknown rather than guessed at. Update `CHECKED_ON` when you recheck it.
- **Token counts are estimates** from average characters per token. Exact counts need the provider's
  counting endpoint, which arrives with the Phase 3 adapters.
- **Behaviour settings are instructions, not enforcement.** The preview shows the text they become.
- **The sign-in pause is per email**, so someone could lock another person out for its length. Put
  per-IP rate limiting in front of `/v1/auth` before opening the service to the internet.
- **No password reset, email verification or invitations.** A person must sign up before they can be
  added to a workspace.
- **Isolation is enforced in application code and foreign keys**, not Postgres row-level security.
- **A harness belongs directly to a workspace.** Projects inside a workspace are not modelled yet.
- **There is no public API credential.** The API works with a signed-in session only.
