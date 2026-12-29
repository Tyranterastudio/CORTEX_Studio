# Running Tyrantera

For whoever keeps a server running. It is one process and one Postgres 16 database. Nothing else holds
state, except the settings.

`compose.yaml` is for one machine: its database password is public and it only listens on localhost.
For anything else, use the same image with your own database and settings.

## Settings that matter

All are in the [README](../README.md#configure-it). Set these before others can reach the server:

| Setting | Why |
|---|---|
| `TYR_ENVIRONMENT=production` and `TYR_COOKIE_SECURE=true` | The server refuses to start with only the first. Serve it over https |
| `TYR_ALLOWED_ORIGINS=["https://your.address"]` | Any other address can be opened, but every change is refused with `origin_not_allowed` |
| `TYR_PUBLIC_URL="https://your.address"` | Links in review notices lead here. Unset, they lead to the first allowed origin |
| `TYR_ALLOW_SIGNUP=false` | Otherwise anyone who finds the address can make an account. Make yours first |
| `TYR_DATABASE_URL` | Holds the password, so treat it as a secret |
| `TYR_SECRET_KEY` | Opens the stored API keys. Without it they are lost. See [Back up](#back-up) |

`TYR_LOG_LEVEL` is `INFO` by default.

**Run one server process per database.** Approvals and reviews wait in the process that runs the harness,
so another process cannot show or answer them. The limit on concurrent runs and the pace of access keys
are counted per process too.

A proxy in front has to pass responses on as they come, and wait at least as long as your longest run.
A run that waits for a reviewer can be silent for 10 minutes.

A process opens at most 15 database connections.

## Start

1. Create an empty database and set `TYR_DATABASE_URL`.
2. Create the tables: `alembic upgrade head`.
3. Start the image's own command. It runs as a user that cannot change the program.
4. Wait until `/readyz` answers 200.

`docker compose up --build` does all of this. Outside the image, run the commands in `backend` with
`uv run` in front, and start the server with the command at the end of the [Dockerfile](../Dockerfile).
Keep its `--timeout-graceful-shutdown`: without it, one run that waits keeps the server from stopping.

## Stop

Send SIGTERM, as `docker compose stop` does. The server takes no new requests, gives open ones
5 seconds, then stops what is left. Runs are recorded as `cancelled`, a running evaluation as
`interrupted`. Reviews and approvals end with their run.

Allow 30 seconds before killing it. It normally takes under 6, but writing those records can take longer
if the database hangs. The exit code is 0 in the container and 143 outside it.

If it is killed, runs in progress leave no record. A running evaluation reads as interrupted after
60 seconds, and until then the workspace cannot start another one.

## Upgrade

1. Stop the server and [back up](#back-up).
2. With the new version, run `alembic upgrade head`. All steps are one transaction, so if one fails
   nothing has changed.
3. Start the new version.

`docker compose up --build` does steps 2 and 3. `alembic current` shows where a database is, and
`alembic check` says whether it matches the program.

To go back, restore the backup and start the old version.

## Back up

Two things, kept in different places, since together they open every stored API key:

- **The database.** A dump taken while the server runs is consistent. It can hold answers of the last
  24 hours, encrypted, for calls with an `Idempotency-Key`.
- **`TYR_SECRET_KEY`**, and any `TYR_OLD_SECRET_KEYS`. It is not in the database.

```sh
pg_dump --format=custom --no-owner --file=tyrantera.dump tyrantera
```

With Docker, without sending the file through the shell, which Windows PowerShell would damage:

```sh
docker compose exec db pg_dump -U tyrantera --format=custom --no-owner --file=/tmp/tyrantera.dump tyrantera
docker compose cp db:/tmp/tyrantera.dump tyrantera.dump
```

## Restore

Restore into an empty database, with the server stopped:

```sh
createdb restored
pg_restore --exit-on-error --single-transaction --no-owner --dbname=restored tyrantera.dump
```

Then point `TYR_DATABASE_URL` at it. With Docker, that address is in `compose.yaml`, so replace the
database instead, once you are sure of the dump:

```sh
docker compose stop app
docker compose cp tyrantera.dump db:/tmp/tyrantera.dump
docker compose exec db dropdb -U tyrantera tyrantera
docker compose exec db createdb -U tyrantera tyrantera
docker compose exec db pg_restore -U tyrantera --exit-on-error --single-transaction --no-owner --dbname=tyrantera /tmp/tyrantera.dump
```

Set the `TYR_SECRET_KEY` from the same time, run
`alembic upgrade head` and start. Under **Settings**, every API key and the address for review notices
should be readable. One that is not has to be entered again. Everything else works without the key.

Try this once before you need it.

## What the health routes tell

| Route | 200 means | Use it for |
|---|---|---|
| `/healthz` | The process answers. It does not look at the database | Restarting: a restart does not help when the database is away |
| `/readyz` | The database answers too. Otherwise 503, normally within 3 seconds | Sending traffic |

Neither checks model servers, or that the tables are up to date. So always migrate first.

## What the logs tell

One JSON object per line on standard error. Uvicorn's own few lines are plain text, and it repeats
unexpected errors.

Each request is logged once, when it ends, as `request` with `method`, `path`, `status`, `duration_ms`
and `request_id`. The caller gets the same id in the `X-Request-Id` header. Every other line about that
request, also from a run or evaluation it started, has the id too.

| `message` | Meaning |
|---|---|
| `database unavailable` | A request got a 503. `error` is what the driver said |
| `unhandled error` | A request got a 500. `exception` says where. This is a defect, so report it |
| `run failed unexpectedly` | The same inside a run, which ends as `internal_error`. Often the database went away while an API key was read |
| `run could not be recorded` | The caller got the answer, but the history has a gap. `run_id` names the run |
| `idempotent call could not be renewed` | The database went away during a run. After a minute of that, a repeat of the call may run |
| `idempotent call could not be released` | The database went away as a call was refused. Its repeats get `call_in_progress` for a minute |
| `old answers could not be deleted` | It is tried again every 5 minutes |
| `review webhook failed` | A notice or a test did not arrive. `error` says why, and so does Settings |
| `review notice left out` | Too many were waiting. The run still waits under Reviews |
| `review notice failed unexpectedly` | Often the database went away. The run still waits under Reviews |
| `evaluation failed unexpectedly` | It ends as interrupted. Start it again |
| `evaluation heartbeat failed` | The database went away. It goes on when the database is back in time |

Status 499 means that the caller left before there was an answer.

**A run that failed is a 200**, because the request itself worked. Look under **Traces**, or ask the
database:

```sql
SELECT started_at, harness_id, status, error_code, error_message, model, duration_ms
FROM harness_runs WHERE status <> 'completed' ORDER BY started_at DESC LIMIT 20;
```

Prompts, responses, tool inputs and keys are not logged. Paths hold ids only.

## When something goes wrong

**The server does not start.** The last lines say why. A setting that is not valid is named without its
value. The server does start without a database.

**503 `database_unavailable`.** Check that Postgres runs and takes connections. The server reconnects by
itself. When a database host disappears without a word, the first requests can take 40 seconds to fail,
later ones 10. Answers of runs still arrive, but those runs may be missing from the history. An evaluation
does not survive an outage at the moment it stores a result: it reads as interrupted, within a minute.

**Every page fails with 500 after an upgrade.** The tables are behind. Run `alembic upgrade head`.

**Runs fail.** The error code says what to do:

| Code | Do |
|---|---|
| `key_not_usable` | Replace the key under **Settings**. If all of them stopped at once, `TYR_SECRET_KEY` changed |
| `rate_limited`, `provider_unavailable`, `network` | The provider or the way to it. The run already retried as its harness says. A fallback model helps |
| `circuit_open` | The model failed several times in a row and is left alone for a while. The run did not call it. The failures before this one say why. It is tried again by itself |
| `provider_timeout`, `run_timeout` | Raise the attempt timeout under Reliability, or the run time under Execution limits |
| `internal_error` | Find the request in the logs |

A run that a fallback model saved is `completed`. The failures before it are in its trace.

**`too_many_runs`.** The workspace has as many runs as `TYR_MAX_CONCURRENT_RUNS` allows. Runs that wait for
a reviewer count.

**Stored API keys cannot be read.** The server has another `TYR_SECRET_KEY` than the one they were
encrypted with. Put the right one back and restart. If it is lost, set a new one and enter each key again.

**`TYR_SECRET_KEY` may have leaked.** Whoever has it and a copy of the database has the API keys and the addresses for
review notices. Replace those at each provider first. Then [replace the server's key](../README.md#let-the-server-store-api-keys).
With Docker, that command is `docker compose run --rm app python -m tyrantera.harness.rekey`.

**Reviewers get no notices.** Under **Settings**, **Review notices** shows what came of the last message, and can
send a test. An address on a private network has to be in `TYR_TOOL_PRIVATE_HOSTS`.

**An access key leaked.** Revoke it under **Releases**. New calls are refused at once. The traces of its runs name it.
