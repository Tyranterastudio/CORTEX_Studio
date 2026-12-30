# Contributing to Cortex Studio

Thank you for helping. Every kind counts: trying it and saying what confused you, reporting a bug, improving the
docs, or changing the code.

## Tell us something

- **Something broke, or was hard to understand:** [open an issue](https://github.com/tyranterastudio-bot/CORTEX_Studio/issues/new/choose).
- **You have an idea:** open an issue before you write much code, so that nobody does work that does not fit.
- **You found a security problem:** do not open an issue. See [SECURITY.md](SECURITY.md).

Leave API keys, access keys and private prompts out of issues, logs and screenshots.

## Change the code

1. Fork the repository, and make a branch from `main`.
2. Set it up as in [Run it from source](README.md#run-it-from-source).
3. Make the change, with a test that fails without it.
4. Run the checks below.
5. Open a pull request that says what changes and why. Small ones are reviewed sooner.

What you contribute is under the [MIT license](LICENSE), like the rest.

### What to look out for

- **The server decides.** Rules, permissions and limits belong in the backend. The browser only shows them.
- **The domain does no input or output.** `backend/tyrantera/harness/domain` imports nothing from the web or database layers.
- **Nothing is pretended.** No invented results, token counts or costs. What is an estimate is called one.
- **Every workspace route checks the role**, and tests that an outsider gets nothing.
- **It works by keyboard and on a phone.** The browser tests check accessibility.
- **A new dependency needs a reason.** Say in the pull request why what is there is not enough.
- **A decision that others will ask about** gets a short record in [docs/adr](docs/adr).

[The architecture](docs/architecture.md) explains how the parts fit together.

## Run the checks

The tests use a real Postgres, in databases of their own. The backend tests drop and recreate every table in theirs, so
never point them at data you want to keep. Create the databases once:

```sh
docker compose up -d db
docker compose exec db createdb -U tyrantera tyrantera_test
docker compose exec db createdb -U tyrantera tyrantera_e2e
```

Windows PowerShell 5 has no `&&`, so run each part there on its own line.

```sh
cd backend  && uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest
cd frontend && npm run lint && npm test && npm run build && npm run e2e
cd sdk/typescript && npm run lint && npm test    # uses the tools installed in frontend
```

`npm run e2e` drives the production build through the real API. It needs Chromium once:
`npx playwright install chromium`. For another browser, install `firefox` or `webkit` and set
`PLAYWRIGHT_BROWSER` to it.

Two more run on GitHub, and you rarely need them yourself:

- `scripts/check-image.sh` builds the Docker image, starts it with a database of its own, checks it and
  removes it again. It needs Docker, curl, and ports 8000 and 15432 free. On Windows, run it in WSL.
- `scripts/check-restart.py` kills and stops real servers in the middle of an evaluation and of background runs, and
  checks that another one finishes them. It takes about 3 minutes and a throwaway database, named in
  `TYR_CHECK_DATABASE_URL`: `cd backend && uv run python ../scripts/check-restart.py`.

## After changing the API or a table

The frontend's types are generated from the API, and the checks fail when they drift. After changing a
route or the harness configuration:

```sh
cd backend  && uv run python -m tyrantera.openapi ../frontend/openapi.json
cd frontend && npm run api:types
```

The types of the TypeScript client are written by hand and compared with the same document, so its
`npm test` fails when what an application sends or gets has changed.

After changing a table: `cd backend && uv run alembic revision --autogenerate -m "what changed"`.
