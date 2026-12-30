<div align="center">

<img src="frontend/public/assets/icon.svg" alt="" width="72">

# Cortex Studio

**Engineer how intelligence behaves.**

The open source model harness studio: design, test, release and watch the control layer around a model.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/tyranterastudio-bot/CORTEX_Studio/actions/workflows/ci.yml/badge.svg)](https://github.com/tyranterastudio-bot/CORTEX_Studio/actions/workflows/ci.yml)

[Quick start](#quick-start) · [User guide](docs/guide.md) · [Architecture](#architecture) · [Contributing](CONTRIBUTING.md)

</div>

![The Builder, showing how the parts of a harness connect to the model](docs/images/builder.png)

> **This is an early release.** Try it on your own computer and tell us what breaks. It is not ready to be opened to the
> public internet: it has no password reset, invitations or email verification yet. The hosted
> model providers have only been tested against stand-ins, not with real keys. See [Known limits](#known-limits).

## Why Cortex Studio

A model on its own is an endpoint. What makes it dependable is everything around it: what it sees, how it
behaves, what it may do, what happens when it fails, and how you know it works. That layer is the
**harness**, and it is often scattered through an application's code.

Cortex Studio makes it one thing that you can edit, version, test and release.

| | |
|---|---|
| **Build** | Instructions, context, models and routing, tools, output contracts, guardrails, retries and limits, checked as you type |
| **Run** | A Playground with streaming, tool approvals, a timeline of each step, and models or revisions side by side |
| **Measure** | Test sets, deterministic checks, a model as judge, and comparison with an earlier evaluation |
| **Release** | Immutable revisions, staging and production, release bars that block a bad revision, and rollback |
| **Call** | An HTTP API with access keys, streaming, background runs and safe repeats, and a TypeScript client |
| **Watch** | Traces, time, tokens and estimated cost. Prompts and responses are stored only if you turn that on |
| **Govern** | Workspaces, private projects, six roles, reviewers for risky runs, encrypted API keys and an audit log |

It runs models on [Ollama](https://ollama.com) on your own machine, on Claude, OpenAI, Google Gemini and Azure, and on
any server that speaks OpenAI's Chat Completions, such as vLLM or LM Studio.

![The Overview of a workspace, filled with sample data](docs/images/overview.png)

_The Overview, filled with sample data._

## Quick start

You need [Git](https://git-scm.com) and [Docker](https://docs.docker.com/get-started/get-docker/), which has to be running.
The commands are the same in PowerShell.

**1. Get it and start it.** The first start builds the image, which takes a few minutes.

```sh
git clone https://github.com/tyranterastudio-bot/CORTEX_Studio.git
cd CORTEX_Studio
docker compose up --build -d
```

**2. Open <http://localhost:8000>** and create an account. It exists only in the database on your computer.

**3. Give it a model.** Either of these:

- **A local one, free.** Install [Ollama](https://ollama.com), then run `ollama pull llama3.2`. On Linux, Ollama also
  [has to listen where the container can reach it](#it-does-not-find-ollama).
- **A hosted one, with your own API key.** The server first needs a key of its own, to encrypt yours with:

  ```sh
  docker compose run --rm --no-deps app python -m tyrantera.core.vault
  ```

  Put the line it prints, `TYR_SECRET_KEY=…`, in a new file called `.env` next to `compose.yaml`, and keep a copy somewhere
  safe. Run `docker compose up -d` again, then store your API key in the Studio under **Settings**. The provider bills you
  for what you use.

**4. Run your first harness.** Choose **New harness**, write something under **Instructions**, add your model under
**Models and routing**, save, and open the **Playground**.

The [user guide](docs/guide.md) goes on from there: tools, guardrails, evaluations, releases and calling a harness
from your application.

### Everyday commands

| To | Run |
|---|---|
| Stop it, and keep your data | `docker compose down` |
| Start it again | `docker compose up -d` |
| See what the server says | `docker compose logs -f app` |
| Get the newest version | [Back up](docs/operations.md#back-up), then `git pull` and `docker compose up --build -d` |
| Delete it **with all its data** | `docker compose down --volumes` |

### If something does not work

- **A port is taken.** The Studio uses 8000 and its database 15432. Stop what uses them, or change the number on the left under
  `ports` in `compose.yaml`. For another port than 8000, also add `TYR_ALLOWED_ORIGINS: '["http://localhost:8001"]'` with
  your port under `environment` of `app`, or every change is refused.
- <a id="it-does-not-find-ollama"></a>**It does not find Ollama.** Check that Ollama runs. On Linux it only listens to the
  machine itself, so start it with `OLLAMA_HOST=172.17.0.1 ollama serve`. Do not use `0.0.0.0`, which opens it to your
  network. For `ollama pull` then, set the same `OLLAMA_HOST`.
- **A local model is too slow.** Raise the attempt timeout under **Reliability** and the run time under **Execution limits**.
- **Anything else.** Look at `docker compose logs app`, and at [what the messages mean](docs/operations.md#what-the-logs-tell).
  If that does not help, [open an issue](https://github.com/tyranterastudio-bot/CORTEX_Studio/issues/new/choose).

## Run it from source

For working on the code. You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/), Node 22.22 or later, and Docker for the
database.

```sh
docker compose up -d db
```

In one terminal, the API on port 8000:

```sh
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn tyrantera.app:create_app --factory --reload --loop tyrantera.core.loop:new_event_loop
```

In another, the app:

```sh
cd frontend
npm ci
npm run dev
```

Open <http://localhost:5173>. The API is described at <http://localhost:8000/docs>. Settings go in `backend/.env`. Here,
`uv run python -m tyrantera.core.vault` in `backend` makes the server's key.

- **With a Postgres 16 of your own**, put `TYR_DATABASE_URL=postgresql+psycopg://user:password@host:port/name` in `backend/.env`.
- **On Windows**, the `--loop` option is needed, because the default event loop does not work with the Postgres driver. If the
  project is in OneDrive and `uv sync` fails on hard links, run `$env:UV_LINK_MODE = "copy"` first.

[CONTRIBUTING.md](CONTRIBUTING.md) has the tests and checks.

## Architecture

One service and one Postgres database. The backend is a modular monolith in Python, and serves the built React app
from the same address.

```mermaid
flowchart LR
  person([Person]) --> web["React app"]
  app([Your application]) -- access key --> api
  web -- session cookie --> api

  subgraph server["FastAPI service"]
    api["HTTP API"] --> services["Services<br/>roles, revisions, releases"]
    api --> runtime["Harness runtime"]
    queue["Queue<br/>evaluations, background runs"] --> runtime
    services --> domain["Domain<br/>configuration, validation, prompts, budget"]
    runtime --> domain
  end

  services --> db[(Postgres)]
  runtime --> db
  queue --> db
  runtime --> models["Models<br/>Ollama, Claude, OpenAI, Gemini, Azure, compatible"]
  runtime --> tools["Your HTTP tools"]
```

What happens to a request. Steps that a harness does not use are skipped:

```mermaid
flowchart TD
  request([Request]) --> access["Check role or key, limits and revision"]
  access --> input["Input and context policies"]
  input --> context["Assemble context, render the prompt"]
  context --> route["Choose the model"]
  route --> model["Call the model"]
  model -- fails --> again["Retry, or fall back to another model"]
  again --> model
  model -- asks for a tool --> tool["Check permission and input, ask for approval, call it"]
  tool --> model
  model -- answers --> contract["Check against the output contract"]
  contract -- does not match --> again
  contract --> output["Output policies, or a reviewer"]
  output --> response([Accepted response])
  output --> trace[("Trace: steps, tokens, cost")]
```

The ideas it rests on:

- **The server decides.** The browser holds no configuration rules. Roles, tool permissions, guardrails and limits are enforced on
  the server, and what a model says is never taken as permission.
- **Revisions never change.** Saving adds one, and the database refuses to edit it. A release names an exact revision.
- **The preview and the run use the same code**, so what you see in the Builder is what the model gets.
- **Nothing fails silently.** A run that a fallback saved still shows the first failure.

| Folder | What is in it |
|---|---|
| `backend/tyrantera/core` | Settings, database, errors, logging, encryption, the queue |
| `backend/tyrantera/identity` | Accounts, sessions, workspaces, roles |
| `backend/tyrantera/audit` | The log of who changed what |
| `backend/tyrantera/harness/domain` | The configuration and its rules, without any input or output |
| `backend/tyrantera/harness/runtime` | Runs a harness: providers, routing, tools, guardrails, retries |
| `backend/migrations` | Database changes |
| `frontend/src/features` | The app, one folder for each part of the product |
| `sdk/typescript` | The client for calling a harness from Node |
| `docs` | The guide, the runbook, the architecture and the decisions behind it |

[docs/architecture.md](docs/architecture.md) has the details, and [docs/adr](docs/adr) the decisions and why they were made.

## Configure it

Put these in `backend/.env` when you run it from source. With Docker, `compose.yaml` reads `TYR_SECRET_KEY`, `TYR_OLD_SECRET_KEYS`
and `TYR_PUBLIC_URL` from the `.env` next to it. Add any other under `environment` of `app`.

| Variable | Default | Meaning |
|---|---|---|
| `TYR_ENVIRONMENT` | `development` | `production` refuses to start without secure cookies, and has no `/docs` page |
| `TYR_DATABASE_URL` | local Postgres | `postgresql+psycopg://user:password@host/db` |
| `TYR_ALLOWED_ORIGINS` | localhost | JSON list of origins whose browsers may make changes |
| `TYR_PUBLIC_URL` | first of `TYR_ALLOWED_ORIGINS` | Where people open the Studio, such as `https://studio.example.com`, for links in review notices |
| `TYR_COOKIE_SECURE` | `false` | Must be `true` in production |
| `TYR_ALLOW_SIGNUP` | `true` | Whether anyone can create an account |
| `TYR_SESSION_TTL_HOURS` | `168` | How long a sign-in lasts |
| `TYR_LOGIN_MAX_FAILURES` | `8` | Failed sign-ins per email before a pause |
| `TYR_LOGIN_WINDOW_MINUTES` | `15` | Length of that pause |
| `TYR_MAX_REQUEST_BYTES` | `1000000` | Largest request accepted |
| `TYR_OLLAMA_URL` | `http://127.0.0.1:11434` | Where Ollama is; empty turns it off |
| `TYR_ANTHROPIC_URL` | `https://api.anthropic.com` | Where Claude models are called; empty turns them off |
| `TYR_OPENAI_URL` | `https://api.openai.com/v1` | Where OpenAI models are called; empty turns them off |
| `TYR_GEMINI_URL` | `https://generativelanguage.googleapis.com` | Where Gemini models are called; empty turns them off |
| `TYR_MAX_CONCURRENT_RUNS` | `4` | Runs at once, per workspace and server process |
| `TYR_MAX_CONCURRENT_EVALUATIONS` | `4` | Evaluations at once, per server process; others wait |
| `TYR_MAX_BACKGROUND_RUNS` | `16` | Background runs at once, per server process. They count towards the limit above too |
| `TYR_MAX_WAITING_RUNS` | `1000` | Background runs that may wait, per workspace |
| `TYR_CIRCUIT_FAILURES` | `5` | Failures in a row after which a model is not called for a while, per workspace and server process |
| `TYR_CIRCUIT_OPEN_SECONDS` | `30` | How long that is, before one call tries it again |
| `TYR_TOOL_PRIVATE_HOSTS` | `[]` | JSON list of `host:port` on a private network that tools and review notices may call |
| `TYR_MODEL_PRIVATE_HOSTS` | `[]` | JSON list of `host:port` on a private network that a harness may name as a model server |
| `TYR_SECRET_KEY` | unset | Encrypts stored API keys, the address for review notices and background runs; without it none can be stored |
| `TYR_OLD_SECRET_KEYS` | `[]` | JSON list of earlier keys, while you replace one |
| `TYR_STATIC_DIR` | unset | Built frontend to serve; set in the Docker image |

## Known limits

- **Accounts are basic.** There is no password reset, invitation or email verification. People sign up before you can add them.
- **Claude, OpenAI, Gemini and Azure** have been tested against stand-ins for their APIs, not yet with real keys. If you try one,
  [tell us how it went](https://github.com/tyranterastudio-bot/CORTEX_Studio/issues/new/choose).
- **One server process for each database.** Approvals and reviews wait in its memory.
- **`compose.yaml` is for one computer.** Its database password is public, and it only listens on localhost.
- **Token counts before a run and all costs are estimates**, from list prices.

[The full list](docs/architecture.md#known-limits) is longer, and the [roadmap](docs/roadmap.md) says what comes next. Before you
run it for others, read [Running Tyrantera](docs/operations.md).

## Contributing

Bug reports, ideas and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) says how to start. Just trying the Studio and
[telling us what confused you](https://github.com/tyranterastudio-bot/CORTEX_Studio/issues/new/choose) helps a lot.

Found a security problem? Please report it privately, as [SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE)
