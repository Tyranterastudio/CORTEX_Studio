"""Evaluations go on when the server process that ran them is gone.

The app's own queue takes nothing here. Evaluators made by the tests stand for server processes.
"""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from tests.conftest import Api, SignUp
from tests.test_evaluations import Slow, add, case, finished, start
from tests.test_runs import FakeOllama, config, ollama, says
from tests.test_tools import ToolServer, asks, server, tool, with_tools
from tyrantera.core import queue
from tyrantera.core.queue import Lease, LeaseLost
from tyrantera.harness.models import Evaluation, EvaluationResult, Harness
from tyrantera.harness.runtime import evaluator as evaluator_module
from tyrantera.harness.runtime.evaluator import Evaluator

__all__ = ["ollama", "server"]


@pytest.fixture(autouse=True)
def quick(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state.evaluator.queue, "_places", 0)
    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.05)
    monkeypatch.setattr(queue, "LOOK_SECONDS", 0.05)


@asynccontextmanager
async def process(app: FastAPI) -> AsyncIterator[Evaluator]:
    evaluator = Evaluator(app.state.sessionmaker, app.state.runner, 4)
    task = asyncio.create_task(evaluator.queue.run())
    try:
        yield evaluator
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def begin(ada: Api, names: Iterable[str], cfg: dict | None = None) -> tuple[dict, str]:
    """A started evaluation whose cases send their own name."""
    harness = await ada.create_harness(config=cfg or config())
    await add(ada, harness, *[case(name, name) for name in names])
    response = await start(ada, harness)
    assert response.status_code == 202, response.text
    return harness, response.json()["id"]


async def read(ada: Api, harness: dict, evaluation_id: str) -> dict:
    url = f"{ada.ws}/harnesses/{harness['id']}/evaluations"
    full = (await ada.http.get(f"{url}/{evaluation_id}")).json()
    [listed] = (await ada.http.get(url)).json()
    assert (listed["status"], listed["waiting"]) == (full["status"], full["waiting"])
    return full


async def asked(ollama: FakeOllama, count: int) -> None:
    async with asyncio.timeout(10):
        while len(ollama.asked) < count:  # noqa: ASYNC110
            await asyncio.sleep(0.01)


def sent(ollama: FakeOllama) -> list[str]:
    return [request["messages"][-1]["content"] for request in ollama.asked]


async def change(app: FastAPI, **values: object) -> None:
    async with app.state.sessionmaker() as session:
        await session.execute(update(Evaluation).values(**values))
        await session.commit()


async def stored(app: FastAPI) -> Evaluation:
    async with app.state.sessionmaker() as session:
        return (await session.scalars(select(Evaluation))).one()


async def test_the_next_server_goes_on_where_the_last_one_stopped(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    ollama.script = [says("1"), httpx.Response(200, stream=Slow()), says("2"), says("3")]
    harness, id_ = await begin(ada, ["One", "Two", "Three"])
    assert (await read(ada, harness, id_))["waiting"] is True
    async with process(app):
        await asked(ollama, 2)
        assert (await read(ada, harness, id_))["waiting"] is False
    left = await read(ada, harness, id_)
    assert (left["status"], left["waiting"], left["finished_at"]) == ("running", True, None)
    assert [r["status"] for r in left["results"]] == ["passed", "pending", "pending"]
    # Another one cannot start as long as this one can go on.
    assert (await start(ada, harness)).json()["error"]["code"] == "evaluation_running"

    async with process(app):
        done = await finished(ada, harness, id_)
    assert (done["status"], done["waiting"], done["note"]) == ("completed", False, None)
    assert done["results"][0] == left["results"][0]
    assert [r["output"] for r in done["results"]] == ["1", "2", "3"]
    assert sent(ollama) == ["One", "Two", "Two", "Three"]


async def test_one_left_by_a_killed_server_is_taken_after_a_minute(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    ollama.script = [says("1")]
    harness, id_ = await begin(ada, ["One"])
    await change(app, owner=uuid.uuid4(), attempts=1, heartbeat_at=func.now())
    async with process(app):
        await asyncio.sleep(0.3)
        assert ollama.asked == []
        assert (await read(ada, harness, id_))["waiting"] is False
        await change(app, heartbeat_at=func.now() - timedelta(seconds=61))
        assert (await finished(ada, harness, id_))["status"] == "completed"
    assert sent(ollama) == ["One"]


async def test_one_that_waits_for_a_lost_server_says_so(app: FastAPI, sign_up: SignUp):
    ada = await sign_up("Ada")
    harness, id_ = await begin(ada, ["One"])
    old = func.now() - timedelta(seconds=90)
    await change(app, owner=uuid.uuid4(), heartbeat_at=old)
    found = await read(ada, harness, id_)
    assert (found["status"], found["waiting"]) == ("running", True)


async def test_a_change_that_may_have_been_made_is_not_repeated(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ada = await sign_up("Ada")
    cfg = with_tools(tool(server, "/save", method="POST", effect="write"))
    ollama.script = [
        asks(("order", {"id": "1"})),
        says("Saved"),
        asks(("order", {"id": "2"})),
        httpx.Response(200, stream=Slow()),
    ]
    harness, id_ = await begin(ada, ["One", "Two", "Three"], cfg)
    async with process(app):
        await asked(ollama, 4)
        row = await stored(app)
        assert (row.acted, row.attempts) == (True, 1)
    async with process(app):
        ended = await finished(ada, harness, id_)
    assert ended["status"] == "interrupted" and ended["finished_at"]
    assert "could repeat the change" in ended["note"]
    assert [r["status"] for r in ended["results"]] == ["passed", "pending", "pending"]
    assert len(server.seen) == 2


async def test_a_case_that_made_its_change_and_has_a_result_does_not_stop_the_rest(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ada = await sign_up("Ada")
    cfg = with_tools(tool(server, "/save", method="POST", effect="write"))
    slow = httpx.Response(200, stream=Slow())
    ollama.script = [asks(("order", {"id": "1"})), says("Saved"), slow, says("2")]
    harness, id_ = await begin(ada, ["One", "Two"], cfg)
    async with process(app):
        await asked(ollama, 3)
        assert (await stored(app)).acted is False
    async with process(app):
        assert (await finished(ada, harness, id_))["status"] == "completed"
    assert len(server.seen) == 1


async def test_two_servers_never_run_a_case_twice(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    names = [f"{who} {n}" for who in ("Ada", "Eve") for n in range(8)]
    ollama.script = [says("Hi") for _ in names]
    mine = await begin(ada, names[:8])
    hers = await begin(eve, names[8:])
    async with process(app), process(app):
        for person, (harness, id_) in ((ada, mine), (eve, hers)):
            assert (await finished(person, harness, id_))["summary"]["passed"] == 8
    assert sorted(sent(ollama)) == sorted(names)


async def test_a_server_that_lost_it_stores_nothing(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch
):
    """The other server takes it while the answer is on its way, and renewing has not noticed."""
    monkeypatch.setattr(queue, "RENEW_SECONDS", 30)
    ada = await sign_up("Ada")
    other = uuid.uuid4()
    refused = asyncio.Event()
    store = Evaluator._store

    async def late(self: Evaluator, *args: object) -> None:
        await change(app, owner=other)
        try:
            await store(self, *args)
        except LeaseLost:
            refused.set()
            raise

    monkeypatch.setattr(Evaluator, "_store", late)
    ollama.script = [says("1"), says("2")]
    harness, id_ = await begin(ada, ["One", "Two"])
    async with process(app):
        await asyncio.wait_for(refused.wait(), 5)
    left = await read(ada, harness, id_)
    assert [r["status"] for r in left["results"]] == ["pending", "pending"]
    assert (await stored(app)).owner == other
    assert sent(ollama) == ["One"]


async def test_a_server_that_lost_it_calls_no_tool(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer,
    monkeypatch: pytest.MonkeyPatch,
):  # fmt: skip
    ada = await sign_up("Ada")
    refused = asyncio.Event()
    acting = Lease.acting

    async def late(self: Lease) -> None:
        await change(app, owner=uuid.uuid4())
        try:
            await acting(self)
        except LeaseLost:
            refused.set()
            raise

    results: list[object] = []

    async def store(*args: object) -> None:
        results.append(args)

    monkeypatch.setattr(Lease, "acting", late)
    monkeypatch.setattr(Evaluator, "_store", store)
    ollama.script = [asks(("order", {"id": "1"})), says("Saved")]
    cfg = with_tools(tool(server, "/save", method="POST", effect="write"))
    harness, id_ = await begin(ada, ["One"], cfg)
    async with process(app):
        await asyncio.wait_for(refused.wait(), 5)
    # It is not a failed case either.
    assert (results, server.seen) == ([], [])
    assert (await read(ada, harness, id_))["status"] == "running"


async def test_nobody_takes_it_while_a_result_is_stored(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch
):
    """Between checking the owner and writing the result, taking it over has to wait."""
    monkeypatch.setattr(queue, "RENEW_SECONDS", 30)
    ada = await sign_up("Ada")
    harness, id_ = await begin(ada, ["One"])
    ollama.script = [says("1")]

    async def free() -> bool:
        """Asked as the queue does, which passes over what is locked."""
        async with app.state.sessionmaker() as session:
            row = select(Evaluation.id).with_for_update(skip_locked=True)
            return await session.scalar(row) is not None

    async with app.state.sessionmaker() as holding:
        # Storing the result has to wait for this.
        await holding.execute(select(EvaluationResult.id).with_for_update())
        async with process(app):
            async with asyncio.timeout(5):
                while await free():  # noqa: ASYNC110
                    await asyncio.sleep(0.02)
            await asyncio.sleep(0.2)
            assert not await free()
            await holding.rollback()
            assert (await finished(ada, harness, id_))["results"][0]["status"] == "passed"


async def test_another_server_can_stop_it(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    ollama.script = [says("1"), httpx.Response(200, stream=Slow())]
    harness, id_ = await begin(ada, ["One", "Two"])
    async with process(app) as evaluator:
        await asked(ollama, 2)
        [task] = evaluator.queue._tasks.values()
        # The app that answers this request is not the one that runs it.
        url = f"{ada.ws}/harnesses/{harness['id']}/evaluations/{id_}/cancel"
        assert (await ada.http.post(url)).status_code == 204
        await asyncio.wait_for(task, 5)
    ended = await read(ada, harness, id_)
    assert (ended["status"], ended["waiting"], ended["note"]) == ("cancelled", False, None)
    assert [r["status"] for r in ended["results"]] == ["passed", "pending"]


async def test_one_that_waits_can_be_stopped(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness, id_ = await begin(ada, ["One"])
    url = f"{ada.ws}/harnesses/{harness['id']}/evaluations/{id_}/cancel"
    assert (await ada.http.post(url)).status_code == 204
    async with process(app):
        await asyncio.sleep(0.2)
    assert (await read(ada, harness, id_))["status"] == "cancelled"
    assert ollama.asked == []


async def test_one_that_takes_servers_down_is_given_up(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness, id_ = await begin(ada, ["One", "Two"])
    await change(app, attempts=3)
    async with process(app):
        ended = await finished(ada, harness, id_)
    assert ended["status"] == "interrupted"
    assert "stopped 3 times" in ended["note"]
    assert ollama.asked == []


async def test_a_result_starts_the_count_again(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    await begin(ada, ["One", "Two"])
    await change(app, attempts=2)
    ollama.script = [says("1"), httpx.Response(200, stream=Slow())]
    async with process(app):
        await asked(ollama, 2)
        assert (await stored(app)).attempts == 1
    assert (await stored(app)).attempts == 0


async def test_a_harness_that_is_gone_does_not_stop_the_queue(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    ollama.script = [httpx.Response(200, stream=Slow()), says("Hi")]
    harness, _ = await begin(ada, ["One"])
    async with process(app) as evaluator:
        await asked(ollama, 1)
        [task] = evaluator.queue._tasks.values()
        async with app.state.sessionmaker() as session:
            await session.delete(await session.get_one(Harness, uuid.UUID(harness["id"])))
            await session.commit()
        await asyncio.wait_for(task, 5)
        other, id_ = await begin(eve, ["Two"])
        assert (await finished(eve, other, id_))["status"] == "completed"


@pytest.mark.parametrize("broken", ["unreadable", "not runnable"])
async def test_a_revision_that_cannot_be_run_any_more_ends_it(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch, broken: str
):
    ada = await sign_up("Ada")
    harness, id_ = await begin(ada, ["One"])

    def unreadable(_: dict) -> None:
        raise ValueError("unsupported harness schema_version: 9")

    if broken == "unreadable":
        monkeypatch.setattr(evaluator_module, "load_config", unreadable)
    else:
        # A revision cannot be changed, so the evaluation is moved to one that has no model.
        assert (await ada.save(harness, config(models=()))).is_success
        await change(app, revision=2)
    async with process(app):
        ended = await finished(ada, harness, id_)
    assert ended["status"] == "interrupted"
    assert ended["note"].startswith("This version of the server cannot run revision")
    assert ended["results"][0]["status"] == "pending"
    async with app.state.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(EvaluationResult)) == 1
    assert ollama.asked == []
