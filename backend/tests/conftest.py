import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from psycopg.errors import DeadlockDetected
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from tyrantera.app import create_app
from tyrantera.core.config import Settings
from tyrantera.core.loop import new_event_loop
from tyrantera.core.vault import new_key

DATABASE_URL = os.environ.get(
    "TYR_TEST_DATABASE_URL",
    "postgresql+psycopg://tyrantera:tyrantera@localhost:15432/tyrantera_test",
)
PASSWORD = "correct horse battery"


def pytest_asyncio_loop_factories() -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    return {"selector": new_event_loop}


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=DATABASE_URL,
        login_max_failures=3,
        secret_key=new_key(),
    )


@pytest.fixture(scope="session")
def _schema() -> None:
    # The schema comes from the real migrations, down and up, so they are tested too.
    root = Path(__file__).parent.parent
    env = {**os.environ, "TYR_DATABASE_URL": DATABASE_URL}
    for step in (["downgrade", "base"], ["upgrade", "head"], ["check"]):
        subprocess.run([sys.executable, "-m", "alembic", *step], cwd=root, env=env, check=True)  # noqa: S603


@pytest.fixture(scope="session")
async def app(settings: Settings, _schema: None) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture(autouse=True)
async def _clean(request: pytest.FixtureRequest) -> None:
    if "app" not in request.fixturenames:
        return
    app = request.getfixturevalue("app")
    # A run that a failed test left behind must not make the next ones fail too.
    await app.state.runner.stop()
    for tries_left in (2, 1, 0):
        try:
            async with app.state.sessionmaker() as session:
                await session.execute(text("TRUNCATE users, workspaces, login_failures CASCADE"))
                await session.commit()
            return
        except OperationalError as exc:
            # It locks every table, while the server's own background work uses some of them.
            if not isinstance(exc.orig, DeadlockDetected) or not tries_left:
                raise


async def no_connection_is_held(app: FastAPI) -> None:
    """Fails when one stays in use. The server looks for work now and then, which soon ends."""
    pool = app.state.sessionmaker.kw["bind"].pool
    async with asyncio.timeout(5):
        while True:
            if not pool.checkedout():
                return
            await asyncio.sleep(0.01)


class Api:
    """A browser signed in as one person, with a shortcut to their own workspace."""

    def __init__(self, http: AsyncClient, me: dict) -> None:
        self.http = http
        self.me = me
        self.workspace_id = me["workspaces"][0]["id"]
        self.ws = f"/v1/workspaces/{self.workspace_id}"

    async def create_harness(self, name: str = "Support", **extra: object) -> dict:
        response = await self.http.post(f"{self.ws}/harnesses", json={"name": name, **extra})
        assert response.status_code == 201, response.text
        return response.json()

    async def save(self, harness: dict, config: dict, **extra: object):
        return await self.http.put(
            f"{self.ws}/harnesses/{harness['id']}/config",
            json={"base_revision": harness["head_revision"], "config": config, **extra},
        )


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        yield http


SignUp = Callable[..., Awaitable[Api]]


@pytest.fixture
async def sign_up(app: FastAPI) -> AsyncIterator[SignUp]:
    clients: list[AsyncClient] = []

    async def _sign_up(name: str = "ada") -> Api:
        http = AsyncClient(transport=ASGITransport(app), base_url="http://test")
        clients.append(http)
        response = await http.post(
            "/v1/auth/register",
            json={"email": f"{name}@example.com", "name": name.title(), "password": PASSWORD},
        )
        assert response.status_code == 201, response.text
        return Api(http, response.json())

    yield _sign_up
    for http in clients:
        await http.aclose()
