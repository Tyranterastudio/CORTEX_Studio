# ADR-0008: Let long work survive a restart, with Postgres as the queue

**Status:** Accepted
**Date:** 2026-12-29
**Deciders:** Claude

## Context

Runs and evaluations live in the server process. A deployment or a crash ends them: an evaluation of 200
cases has to start over, and an application that called a harness gets a broken connection. The specification asks
for background jobs and queue-based evaluation.

The team is small, the only service besides the server is Postgres 16, and the work is slow and
low in number: a model call takes seconds, so thousands of jobs an hour is already a lot.

## Options considered

| | Postgres rows with leases | Redis with a job library | A broker (RabbitMQ, SQS) | A workflow engine (Temporal) |
|---|---|---|---|---|
| New services | None | One | One | Several |
| Job and record change together | Yes, one transaction | No | No | No |
| Speed | Hundreds of jobs a second | Far more | Far more | Enough |
| What is left to write | Claiming, leases, retries | Little | Leases and state | Rewriting the engine as workflows |

## Decision

Postgres. The rows that describe the work are the queue, so there is no second list that can disagree
with them.

- **A lease, not a lock.** A process claims a row with one statement (`FOR UPDATE SKIP LOCKED`), writes its
  own random id as the owner, commits, and renews a time every 5 seconds. No transaction is open while a
  model works. After 60 seconds without a sign of life another process may claim the row.
- **The owner is checked on every write.** A process that was only slow finds out that it has lost the
  row, stops, and changes nothing.
- **A server that stops in order gives its work back at once**, so the next one goes on without waiting.
- **At most three attempts.** Work that takes the server down with it must not do so for ever.
- **What may have changed something is not repeated.** Before a tool that can change data is called, that is
  written down and committed. If the process is lost after that, the work ends as interrupted and says
  why, since nobody can know whether the tool had done its job. Work without such a call starts again.
- **Processes look for work when it is added and every few seconds.** `LISTEN` would be faster by a moment,
  and needs a connection of its own.

**Evaluations** use it as they are. The cases that are still pending are what is left to do.

**Runs** use it when an application asks for that with `"background": true`. It gets the id of the run at
once and looks the run up later. A run somebody watches stays as it was: when the server goes, so does the
connection, and there is nobody to give the rest to. Input and answer of a background run are encrypted
with the server's key and deleted after 24 hours. A server without a key refuses such runs.

## Consequences

- One more write every 5 seconds for each piece of work.
- Work starts up to a few seconds late when another process has to pick it up.
- If the queue ever has to do far more than hundreds of jobs a second, it has to move. The parts to change
  are claiming and renewing.
