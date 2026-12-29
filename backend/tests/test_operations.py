"""What whoever runs the server relies on: readiness, the log, and what a browser may load."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests.conftest import DATABASE_URL, SignUp
from tyrantera.app import create_app
from tyrantera.core import schema
from tyrantera.core.config import Settings
from tyrantera.core.logging import JsonFormatter

LOGIN = {"email": "ada@example.com", "password": "correct horse battery"}
Logged = Callable[[], list[dict]]


@pytest.fixture
def logged(caplog: pytest.LogCaptureFixture) -> Logged:
    return lambda: [json.loads(JsonFormatter().format(r)) for r in caplog.records]


async def until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while True:
            if done():
                return
            await asyncio.sleep(0.02)


# Migrations


@asynccontextmanager
async def database(app: FastAPI, version: str | None) -> AsyncIterator[str]:
    """The address of a database at this version, that has no other tables."""
    async with app.state.sessionmaker() as session:
        await session.execute(text("CREATE SCHEMA other"))
        if version is not None:
            await session.execute(text("CREATE TABLE other.alembic_version (version_num text)"))
            await session.execute(
                text("INSERT INTO other.alembic_version VALUES (:version)"), {"version": version}
            )
        await session.commit()
        try:
            yield f"{DATABASE_URL}?options=-csearch_path%3Dother"
        finally:
            await session.execute(text("DROP SCHEMA other CASCADE"))
            await session.commit()


@asynccontextmanager
async def serve(url: str) -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(_env_file=None, environment="test", database_url=url))
    transport = ASGITransport(app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as http,
    ):
        yield http


@pytest.fixture
def _listening(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """`create_app` replaces the handlers of the log, so listen where the messages are written."""
    monkeypatch.setattr(schema, "CHECK_SECONDS", 0.05)
    logger = logging.getLogger("tyrantera")
    logger.addHandler(caplog.handler)
    yield
    logger.removeHandler(caplog.handler)


@pytest.mark.parametrize("version", [None, "0011"])
@pytest.mark.usefixtures("_listening")
async def test_a_database_without_the_migrations_is_not_ready(
    app: FastAPI, logged: Logged, version: str | None
):
    def said(message: str) -> int:
        return [e["message"] for e in logged()].count(message)

    behind = "database is behind the server, run: alembic upgrade head"
    async with database(app, version) as url, serve(url) as http:
        # The log says it at the start, before anyone asks, and once.
        await until(lambda: said(behind) == 1)
        await asyncio.sleep(0.2)
        assert said(behind) == 1
        assert (await http.get("/healthz")).status_code == 200
        # A person who signs in reads the same as the load balancer.
        for answer in (await http.get("/readyz"), await http.post("/v1/auth/login", json=LOGIN)):
            assert answer.status_code == 503
            error = answer.json()["error"]
            assert error["code"] == "database_not_migrated"
            assert "alembic upgrade head" in error["message"]
        if version is None:
            return
        async with app.state.sessionmaker() as session:
            newest = (await session.scalar(text("SELECT version_num FROM alembic_version"))) or ""
            await session.execute(
                text("UPDATE other.alembic_version SET version_num = :newest"), {"newest": newest}
            )
            await session.commit()
        # Without a restart.
        assert (await http.get("/readyz")).status_code == 200
        await until(lambda: said("database is ready") == 1)


@pytest.mark.usefixtures("_listening")
async def test_a_database_that_a_newer_server_migrated_is_ready(app: FastAPI, logged: Logged):
    async with database(app, "9999") as url, serve(url) as http:
        assert (await http.get("/readyz")).json() == {"status": "ready"}
        await until(lambda: "database is newer than the server" in [e["message"] for e in logged()])
        # What this server needs may be gone. Then it says why.
        answer = await http.post("/v1/auth/login", json=LOGIN)
        assert (answer.status_code, answer.json()["error"]["code"]) == (503, "database_newer")


async def test_a_missing_table_in_a_migrated_database_is_a_defect(app: FastAPI):
    [newest] = schema.Migrations().newest
    async with database(app, newest) as url, serve(url) as http:
        answer = await http.post("/v1/auth/login", json=LOGIN)
    assert (answer.status_code, answer.json()["error"]["code"]) == (500, "internal_error")


@pytest.mark.usefixtures("_listening")
async def test_a_database_that_is_away_at_the_start_is_waited_for(
    app: FastAPI, logged: Logged, monkeypatch: pytest.MonkeyPatch
):
    real, away = schema.Migrations.state, [True]

    async def state(self: schema.Migrations, session) -> schema.State:
        if away[0]:
            raise ConnectionRefusedError("nobody there")
        return await real(self, session)

    monkeypatch.setattr(schema.Migrations, "state", state)

    def said() -> list[str]:
        return [e["message"] for e in logged() if e["logger"] == schema.__name__]

    async with serve(DATABASE_URL):
        await until(lambda: said() == ["database does not answer yet"])
        away[0] = False
        await until(lambda: said() == ["database does not answer yet", "database is ready"])


# Behind a proxy


@pytest.mark.parametrize(
    ("trusted", "caller", "forwarded", "expected"),
    [
        # Nobody is believed unless the server is told whom to believe.
        ("127.0.0.1", "203.0.113.9", "198.51.100.1", "203.0.113.9"),
        ("10.0.0.2", "10.0.0.2", "203.0.113.9", "203.0.113.9"),
        # The proxy adds the address it saw after what the caller made up.
        ("10.0.0.2", "10.0.0.2", "198.51.100.1, 203.0.113.9", "203.0.113.9"),
        ("10.0.0.0/8", "10.0.0.2", "198.51.100.1, 203.0.113.9, 10.0.0.7", "203.0.113.9"),
    ],
)
async def test_the_log_names_the_caller_and_not_what_it_claims(
    app: FastAPI,
    sign_up: SignUp,
    logged: Logged,
    caplog: pytest.LogCaptureFixture,
    trusted: str,
    caller: str,
    forwarded: str,
    expected: str,
):
    """Through Uvicorn's own handling of the header, set up as docs/operations.md says."""
    await sign_up("ada")
    server = uvicorn.Config(app, forwarded_allow_ips=trusted, log_config=None, lifespan="off")
    server.load()
    caplog.clear()
    caplog.set_level("INFO", logger="tyrantera.access")
    transport = ASGITransport(server.loaded_app, client=(caller, 1234))
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        statuses = [
            (
                await http.post(
                    "/v1/auth/login",
                    json={**LOGIN, "password": "wrong"},
                    headers={"X-Forwarded-For": f"192.0.2.{n}, {forwarded}"},
                )
            ).status_code
            for n in range(4)
        ]
    # The pause is per account, so another address does not get around it.
    assert statuses == [401, 401, 401, 429]
    assert [e["client"] for e in logged() if e["message"] == "request"] == [expected] * 4


# The API document


async def test_the_api_page_loads_one_fixed_script_and_nothing_else():
    app = create_app(Settings(_env_file=None, environment="development"))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        page = await http.get("/docs")
        assert (await http.get("/redoc")).status_code == 404
    policy = page.headers["Content-Security-Policy"]
    assert policy.startswith("default-src 'none'; script-src https://cdn.jsdelivr.net/npm/")
    assert "'unsafe-inline'" not in policy.split("style-src")[0]
    assert page.text.count("https://") == page.text.count('integrity="sha384-') == 2
    assert "@5/" not in page.text


async def test_production_has_the_document_without_the_page():
    settings = Settings(_env_file=None, environment="production", cookie_secure=True)
    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        assert (await http.get("/docs")).status_code == 404
        document = (await http.get("/openapi.json")).json()
    assert "/v1/harnesses/{harness_id}/runs" in document["paths"]
