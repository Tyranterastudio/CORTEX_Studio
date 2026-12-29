# ADR-0007: Keep an encrypted answer for calls that may be repeated

**Status:** Accepted
**Date:** 2026-12-28
**Deciders:** Claude

## Context

An application that loses its connection cannot know whether the harness ran. Calling again costs
money and can call tools twice. An `Idempotency-Key` solves that, but a repeat needs the first answer, and
Tyrantera stores no responses unless a harness asks for it.

## Options considered

**A. Keep answers in memory.** Nothing is written, but a restart forgets them, and two processes can
both run the call.

**B. Store only that the call ran.** A repeat learns the status, not the answer. The caller then has no
way to get it, so it makes a new call, which is what this is meant to prevent.

**C. Require that the harness stores content.** No new storage, but it keeps the prompts too, for as long as
runs are kept, and unencrypted. One header should not take that.

**D. Store the answer for 24 hours, encrypted, only for calls with the header.**

## Decision

Option D. The header is the caller's request to keep it, and the README says so.

- **What is stored** is the JSON the caller got, and nothing of how it came about. A blocked text is not in
  that JSON, so it is not stored.
- **The name and the body are stored as hashes keyed with the access key.** The server only knows that key
  while it is being called, so someone with the database cannot test guesses at a short prompt.
- **The server's vault encrypts the answer.** Each answer opens only in its own row. Without a vault, the
  key is derived from the access key, so an answer is never stored readable. That derived key would do for
  every server and is safer against someone with both the database and the server's key. The vault is used
  so that there is one place to connect a key service to.
- **A run with the header goes on when the caller leaves.** Otherwise a lost connection, the main reason to
  repeat, would leave only a cancelled run to return. The limits of the harness still end it.
- **A failed run is an answer too.** Running again could repeat what its tools did. A caller that wants
  another attempt uses a new name.
- **A run the server lost may run again.** Refusing for 24 hours would be safer for tools, but the caller
  could not get any answer. A run that is alive renews its claim every 5 seconds, and 60 seconds without that
  frees it. A server that is stopped properly frees it at once.
- **A repeated stream has `started` and `result` only.** Provisional text is not stored, and pretending to
  stream it would show something that did not happen.
- **`stream` is part of the body**, so asking for the other form with the same name is refused.
- **Every call counts towards the key's pace**, repeats too, and that is checked before anything is written.
  Looking up a run is counted apart: 60 a minute, or the pace of the key if that is higher. A finished
  run does not change, so an application needs to look once per run.

The claim is one statement on a unique index, committed before the run. No transaction or lock is open while
a model works, which rules out holding a row lock or an advisory lock instead of the heartbeat.

## Consequences

- A caller cannot stop a run that has the header.
- Each such run costs three writes and one more every 5 seconds.
- Expired answers count as gone at once. They are deleted within 5 minutes while a server runs, and
  otherwise when one starts. Backups can hold them for longer.
- Once an old server key is removed, answers it encrypted cannot be read. A repeat is then refused with
  `answer_unreadable` and does not run.
