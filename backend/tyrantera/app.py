import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

import httpx2
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.middleware.gzip import GZipMiddleware

from tyrantera.audit.api import router as audit_router
from tyrantera.core import docs, schema
from tyrantera.core.config import Settings, get_settings
from tyrantera.core.db import SessionDep, make_engine, make_sessionmaker
from tyrantera.core.errors import ErrorResponse, NotFound, install_error_handlers
from tyrantera.core.logging import configure_logging
from tyrantera.core.middleware import RequestGuard
from tyrantera.core.queue import Queue
from tyrantera.core.rate import RateLimit
from tyrantera.harness.access_key_api import router as access_key_router
from tyrantera.harness.api import router as harness_router
from tyrantera.harness.background import BackgroundRuns
from tyrantera.harness.case_api import router as case_router
from tyrantera.harness.credential_api import router as credential_router
from tyrantera.harness.credentials import model_urls
from tyrantera.harness.domain.config import Provider
from tyrantera.harness.evaluation_api import router as evaluation_router
from tyrantera.harness.fragment_api import router as fragment_router
from tyrantera.harness.idempotency import sweep
from tyrantera.harness.overview_api import router as overview_router
from tyrantera.harness.project_api import router as project_router
from tyrantera.harness.public_api import router as public_router
from tyrantera.harness.release_api import router as release_router
from tyrantera.harness.review_api import router as review_router
from tyrantera.harness.review_webhook import ReviewWebhooks
from tyrantera.harness.review_webhook_api import router as review_webhook_router
from tyrantera.harness.run_api import router as run_router
from tyrantera.harness.runtime import anthropic
from tyrantera.harness.runtime.circuit import Circuits
from tyrantera.harness.runtime.evaluator import Evaluator
from tyrantera.harness.runtime.gemini import Gemini
from tyrantera.harness.runtime.http_tool import HttpTools
from tyrantera.harness.runtime.network import Network
from tyrantera.harness.runtime.ollama import Ollama, make_client
from tyrantera.harness.runtime.openai import ChatCompletions, Responses
from tyrantera.harness.runtime.runner import Runner, WithKeys
from tyrantera.harness.runtime.webhook import WebhookSender
from tyrantera.harness.runtime.wire import Wire
from tyrantera.harness.trace_api import router as trace_router
from tyrantera.identity.api import router as identity_router

_ERRORS: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": ErrorResponse, "description": "The request was refused"},
}

# CodeMirror injects its styles at runtime, hence 'unsafe-inline' for styles only.
_CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url)
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.vault = settings.make_vault()
        async with (
            make_client(settings.ollama_url) as client,
            anthropic.make_client() as claude,
        ):
            app.state.ollama = Ollama(client) if settings.ollama_url else None
            tool_network = Network(settings.tool_private_hosts)
            model_network = Network(settings.model_private_hosts)
            app.state.networks = [tool_network, model_network]
            app.state.wire = Wire(model_network)
            app.state.review_webhooks = ReviewWebhooks(
                app.state.sessionmaker,
                WebhookSender(tool_network),
                app.state.vault,
                settings.studio_url(),
            )
            app.state.runner = Runner(
                app.state.sessionmaker,
                {Provider.ollama: app.state.ollama} if app.state.ollama else {},
                tools=HttpTools(tool_network),
                vault=app.state.vault,
                max_concurrent=settings.max_concurrent_runs,
                circuits=Circuits(settings.circuit_failures, settings.circuit_open_seconds),
                with_keys=_with_keys(settings, claude, app.state.wire),
                announce=app.state.review_webhooks.announce,
            )
            app.state.access_key_rate = RateLimit()
            app.state.access_key_reads = RateLimit()
            app.state.evaluator = Evaluator(
                app.state.sessionmaker, app.state.runner, settings.max_concurrent_evaluations
            )
            app.state.background_runs = BackgroundRuns(
                app.state.sessionmaker, app.state.runner, app.state.vault, settings
            )
            app.state.migrations = schema.Migrations()
            background = asyncio.create_task(
                _in_background(
                    app.state.migrations,
                    app.state.sessionmaker,
                    app.state.evaluator.queue,
                    app.state.background_runs.queue,
                )
            )
            yield
            background.cancel()
            # The queues give back what they were doing, and use the runner until then.
            await asyncio.wait({background})
            await app.state.runner.stop()
            await app.state.review_webhooks.stop()
        await engine.dispose()

    app = FastAPI(
        title="Tyrantera API", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.add_middleware(
        RequestGuard,
        max_bytes=settings.max_request_bytes,
        allowed_origins=settings.allowed_origins,
    )
    install_error_handlers(app)
    schema.install(app)
    for router in (
        identity_router,
        harness_router,
        project_router,
        fragment_router,
        run_router,
        review_router,
        review_webhook_router,
        trace_router,
        overview_router,
        case_router,
        evaluation_router,
        release_router,
        credential_router,
        access_key_router,
        public_router,
        audit_router,
    ):
        app.include_router(router, responses=_ERRORS)

    @app.get("/healthz", tags=["operations"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["operations"])
    async def readyz(session: SessionDep) -> dict[str, str]:
        await app.state.migrations.ready(session)
        return {"status": "ready"}

    if settings.environment != "production":
        docs.install(app)
    if settings.static_dir:
        _serve_frontend(app, settings.static_dir)
    return app


async def _in_background(
    migrations: schema.Migrations, maker: async_sessionmaker[AsyncSession], *queues: Queue[Any]
) -> None:
    await migrations.wait(maker)
    # When it is cancelled, a group waits until all of them have ended. `gather` would not.
    async with asyncio.TaskGroup() as group:
        group.create_task(sweep(maker))
        for queue in queues:
            group.create_task(queue.run())


def _with_keys(
    settings: Settings, claude: httpx2.AsyncClient, wire: Wire
) -> dict[Provider, WithKeys]:
    """The providers that call with a workspace's own keys. One without an address is off."""
    chat = partial(ChatCompletions, wire)
    providers: dict[Provider, WithKeys] = {
        Provider.azure: partial(Responses, wire, None),
        Provider.openai_compatible: chat,
        Provider.self_hosted: chat,
    }
    urls = model_urls(settings)
    if url := urls.get(Provider.anthropic):
        providers[Provider.anthropic] = partial(anthropic.Anthropic, claude, url)
    if url := urls.get(Provider.openai):
        providers[Provider.openai] = partial(Responses, wire, url)
    if url := urls.get(Provider.google_gemini):
        providers[Provider.google_gemini] = partial(Gemini, wire, url)
    return providers


def _serve_frontend(app: FastAPI, static_dir: Path) -> None:
    # Only these files. They hold no secrets, and runs have to be streamed as they are.
    assets = GZipMiddleware(StaticFiles(directory=static_dir / "assets"))
    app.mount("/assets", assets, name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path == "v1" or path.startswith("v1/"):
            raise NotFound("No such endpoint.")
        return FileResponse(
            static_dir / "index.html",
            headers={"Cache-Control": "no-cache", "Content-Security-Policy": _CSP},
        )
