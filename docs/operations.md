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

A process opens at most 15 database connections.

## Behind a proxy

A proxy in front, which also does https, has to:

- **Pass responses on as they come**, and wait at least as long as your longest run. A run that waits for a
  reviewer can be silent for 10 minutes.
- **Say who is calling.** It adds the address it saw to the end of `X-Forwarded-For`, and sets
  `X-Forwarded-Proto`. In nginx:
  `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` and
  `proxy_set_header X-Forwarded-Proto $scheme;`.
- **Limit requests to `/v1/auth` per address**, for example with nginx's `limit_req`. The server's own pause
  is per account, so nobody gets around it by changing address, but it does not stop someone who tries
  one password on many accounts, or makes many accounts.

Then tell the server which proxy to believe, with the environment variable `FORWARDED_ALLOW_IPS`: one or
more addresses or networks with commas between, such as `10.0.0.2` or `172.18.0.0/16`. It belongs to Uvicorn,
so it has no `TYR_` and does not work from `backend/.env`. Unset, only a proxy on the same machine is
believed (`127.0.0.1` and `::1`), which does not include one outside the server's container.

- The server takes the last address in the header that is not a proxy you named. What a caller wrote
  there itself comes earlier and is ignored.
- **Never set it to `*`.** Then the first address counts, which any caller can make up.
- Let only the proxy reach the server's port. Name only addresses that nobody else can call from.

To check it, call `/healthz` through the proxy and look at `client` in the log. If that is the proxy's address,
the proxy is not in the list.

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
5 seconds, then stops what is left. Runs are recorded as `cancelled`. Reviews and approvals end with their
run. Background runs and a running evaluation are given back, and the next server with room goes on with
them within seconds. A background run, or the case that was under way, is run again. If a tool that can
change something was called in it, it ends as `interrupted` instead.

Allow 30 seconds before killing it. It normally takes under 6, but writing those records can take longer
if the database hangs. The exit code is 0 in the container and 143 outside it.

If it is killed, runs in progress leave no record. Another server goes on with background runs and a
running evaluation after 60 seconds, with the same exception. Until an evaluation has ended or been
stopped, the workspace cannot start another one.

## Upgrade

1. Stop the server and [back up](#back-up).
2. With the new version, run `alembic upgrade head`. All steps are one transaction, so if one fails
   nothing has changed.
3. Start the new version.

If you forget step 2, the server starts but is not ready: `/readyz` answers 503 `database_not_migrated`, pages
say what to do, and so does the log. It goes on by itself once you have run it.

A server whose database is newer than itself stays ready. So old servers can go on while new ones start,
as long as nothing they use was removed. If something was, those requests get 503 `database_newer`.

**From a version before migration 0014, stop every old server first.** Those do not know that evaluations
can be taken over, so an old and a new server would both run the same cases. An evaluation that a killed old
server left goes on when the new one starts. It ends as `interrupted` instead if its harness has a tool that
can change something without approval, or if it was left more than a day ago.

`docker compose up --build` does steps 2 and 3. `alembic current` shows where a database is, and
`alembic check` says whether it matches the program.

To go back, restore the backup and start the old version.

## Back up

Two things, kept in different places, since together they open every stored API key:

- **The database.** A dump taken while the server runs is consistent. It can hold answers of the last
  24 hours, encrypted, for calls with an `Idempotency-Key` and for background runs, and the input of those that
  have not ended. After a restore, background runs that were waiting then are run, also if they already have been.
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
| `/readyz` | The database answers too, and its migrations have been run. Otherwise 503, normally within 3 seconds, with a `code`: `database_unavailable` or `database_not_migrated` | Sending traffic |

`/readyz` costs one small query. Neither route checks model servers.

## What the logs tell

One JSON object per line on standard error. Uvicorn's own few lines are plain text, and it repeats
unexpected errors.

Each request is logged once, when it ends, as `request` with `method`, `path`, `status`, `duration_ms`,
`client` and `request_id`. `client` is the caller's address, if [the proxy is set up](#behind-a-proxy). An
address can be personal data, so keep logs no longer than you need. The caller gets the same id in the `X-Request-Id` header. Every other line about that
request, also from a run or evaluation it started, has the id too.

| `message` | Meaning |
|---|---|
| `database is behind the server, run: alembic upgrade head` | Tables are missing. Run it. The server notices by itself and logs `database is ready` |
| `database is newer than the server` | A newer version has migrated it. Expected during an upgrade |
| `database does not answer yet` | At the start only. `error` is what the driver said. It keeps trying |
| `database unavailable` | A request got a 503. `error` is what the driver said |
| `unhandled error` | A request got a 500. `exception` says where. This is a defect, so report it |
| `run failed unexpectedly` | The same inside a run, which ends as `internal_error`. Often the database went away while an API key was read |
| `run could not be recorded` | The caller got the answer, but the history has a gap. `run_id` names the run |
| `idempotent call could not be renewed` | The database went away during a run. After a minute of that, a repeat of the call may run |
| `idempotent call could not be released` | The database went away as a call was refused. Its repeats get `call_in_progress` for a minute |
| `old answers could not be deleted` | It is tried again every 5 minutes |
| `could not look for work` | The database went away. The queue tries again every few seconds |
| `work could not be renewed` | The same during a background run. After 40 seconds of that the run stops, and starts again later |
| `work was left unfinished` | `exception` says why. It is tried again after a minute, three times at most |
| `background run is encrypted with a key this server does not have` | Add that key to `TYR_OLD_SECRET_KEYS` and restart. Said once for each key |
| `review webhook failed` | A notice or a test did not arrive. `error` says why, and so does Settings |
| `review notice left out` | Too many were waiting. The run still waits under Reviews |
| `review notice failed unexpectedly` | Often the database went away. The run still waits under Reviews |
| `could not look for work` | The database went away. Evaluations wait until it is back |
| `work could not be renewed` | The same during an evaluation. After 40 seconds it is stopped, and a server goes on with it later |
| `work was left unfinished` | An evaluation failed, often because the database went away. It is tried again after a minute, up to three times without a new result |
| `evaluation has a configuration that cannot be read` | It ended as interrupted. A newer version of the server may have saved that revision |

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
later ones 10. Answers of runs still arrive, but those runs may be missing from the history. Evaluations go
on within about a minute after the database is back.

**503 `database_not_migrated`.** The tables are behind. Run `alembic upgrade head`. No restart is needed.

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

**`too_many_waiting`.** Background runs come in faster than they are run. Raise `TYR_MAX_CONCURRENT_RUNS`, which holds
for each workspace, and `TYR_MAX_BACKGROUND_RUNS`, which holds for the server. To see what waits:

```sql
SELECT workspace_id, count(*) FILTER (WHERE owner IS NULL) AS waiting, count(owner) AS running, min(created_at)
FROM background_runs WHERE ended_at IS NULL GROUP BY workspace_id;
```

**Stored API keys cannot be read.** The server has another `TYR_SECRET_KEY` than the one they were
encrypted with. Put the right one back and restart. If it is lost, set a new one and enter each key again.

**`TYR_SECRET_KEY` may have leaked.** Whoever has it and a copy of the database has the API keys and the addresses for
review notices. Replace those at each provider first. Then [replace the server's key](../README.md#let-the-server-store-api-keys).
With Docker, that command is `docker compose run --rm app python -m tyrantera.harness.rekey`.

**Reviewers get no notices.** Under **Settings**, **Review notices** shows what came of the last message, and can
send a test. An address on a private network has to be in `TYR_TOOL_PRIVATE_HOSTS`.

**An access key leaked.** Revoke it under **Releases**. New calls are refused at once. The traces of its runs name it.

## Known vulnerabilities in dependencies

These compare the exact versions in use with the public lists. They say what to look at, not whether it
matters here:

```sh
cd backend  && uv audit
cd frontend && npm audit
```

They are not part of CI, because a new entry in a list would then fail changes that have nothing to do with
it. Run them before a release. The TypeScript client has no dependencies.
