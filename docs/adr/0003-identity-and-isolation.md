# ADR-0003: Built-in accounts, with workspaces as the tenant boundary

**Status:** Accepted
**Date:** 2026-12-25
**Deciders:** Claude

## Context

Phase 1 requires workspace authorization, and there was no identity system to use.

## Options considered

**A. A hosted identity provider.** Offers single sign-on, multi-factor sign-in and password reset. It
needs an account, keys and a vendor choice that belong to the owner.

**B. Built-in email and password with server-side sessions.** Works anywhere with only Postgres, and
sessions can be revoked at once. Password reset and multi-factor sign-in are ours to build.

**C. Built-in with JWTs.** Avoids a session lookup, but a token cannot be revoked before it expires.

## Decision

Option B, kept narrow. Everything outside `identity` depends only on `require(permission)`, which
returns the user, workspace and role. Moving to a provider later replaces how a user is resolved and
leaves the rest alone.

- Passwords use Argon2id. Sessions are random tokens in an `HttpOnly`, `SameSite=Lax` cookie, and
  the database keeps only their hash.
- Writes from an unknown `Origin` are refused, as a second defence against cross-site requests.
- Roles map to permissions in one table in `identity/access.py`.
- Someone who is not a member gets `404` for a workspace, whether or not it exists.

## Consequences

- No external dependency is needed to run or test the product.
- Password reset and email verification are missing until email sending exists.
- Revisit before the first external customer. Single sign-on is the likely reason to choose A.
