"""Runs that an application comes back for, on one server, on two, and on one that dies."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update

from tests.conftest import DATABASE_URL, SignUp
from tests.test_access_keys import HI, keys_url, make, release, secret, two_revisions
from tests.test_guardrails import policy
from tests.test_idempotency import (
    Gate,
    ask,
    everything_stored,
    holds,
    look_up,
    refusal,
    released,
    until,
)
from tests.test_reviews import waiting
from tests.test_runs import SHOW, FakeOllama, config, ollama, says
from tests.test_tools import ToolServer, asks, server, tool, with_tools
from tyrantera.app import create_app
from tyrantera.core import queue
from tyrantera.core.config import Settings
from tyrantera.core.vault import CannotOpen, LocalVault, decode_key, new_key
from tyrantera.harness import idempotency
from tyrantera.harness.models import BackgroundRun, HarnessRun, IdempotentCall

__all__ = ["ollama", "server"]


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue, "RENEW_SECONDS", 0.1)
    monkeypatch.setattr(queue, "LOOK_SECONDS", 0.1)


async def background(
    http: AsyncClient, harness: dict, key: str, name: str | None = None, **changed
) -> dict:
    answer = await ask(http, harness, key, name, background=True, **changed)
    assert answer.status_code == 202, answer.text
    return answer.json()


async def cancel(http: AsyncClient, harness: dict, key: str, run_id: str) -> httpx.Response:
    url = f"/v1/harnesses/{harness['id']}/runs/{run_id}/cancel"
    return await http.post(url, headers={"Authorization": f"Bearer {key}"})


async def row(app: FastAPI, run_id: str) -> BackgroundRun | None:
    async with app.state.sessionmaker() as session:
        return await session.get(BackgroundRun, uuid.UUID(run_id))


async def recorded(app: FastAPI) -> list[HarnessRun]:
    async with app.state.sessionmaker() as session:
        return list(await session.scalars(select(HarnessRun)))


async def change(app: FastAPI, **values: object) -> None:
    async with app.state.sessionmaker() as session:
        await session.execute(update(BackgroundRun).values(**values))
        await session.commit()


async def ended(app: FastAPI, *run_ids: str) -> None:
    """Wait without asking the API, which counts how often a key asks."""

    async def reached() -> bool:
        async with app.state.sessionmaker() as session:
            open_ = await session.scalar(
                select(func.count())
                .select_from(BackgroundRun)
                .where(BackgroundRun.id.in_(run_ids), BackgroundRun.ended_at.is_(None))
            )
        return not open_

    await until(reached)


async def once(condition: Callable[[], object]) -> None:
    async def reached() -> bool:
        return bool(condition())

    await until(reached)


@asynccontextmanager
async def paused(app: FastAPI) -> AsyncIterator[None]:
    """A server that takes nothing new from the queue."""
    jobs = app.state.background_runs.queue
    places, jobs._places = jobs._places, 0
    try:
        yield
    finally:
        jobs._places = places
        jobs.added()


@asynccontextmanager
async def another(settings: Settings, app: FastAPI) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    """Another server on the same database, with the same models."""
    second = create_app(settings)
    async with second.router.lifespan_context(second):
        second.state.runner.providers = app.state.runner.providers
        second.state.runner.tools = app.state.runner.tools
        async with AsyncClient(transport=ASGITransport(second), base_url="http://test") as http:
            yield second, http


# From the start to the answer


async def test_it_is_started_and_looked_up_later(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Héllo\0")]
    runs = f"{ada.ws}/harnesses/{harness['id']}/runs"
    async with paused(app):
        first = await background(client, harness, key)
        assert first == {
            "id": first["id"],
            "status": "queued",
            "revision": 1,
            "stage": "production",
            "output": None,
            "failure_message": "",
            "error": None,
            "cut_off": False,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "duration_ms": None,
        }
        assert (await look_up(client, harness, key, first["id"])).json() == first
    await asyncio.wait_for(gate.asked.wait(), 5)
    going = await look_up(client, harness, key, first["id"])
    assert going.json() == first | {"status": "running"}
    listed = (await ada.http.get(runs)).json()
    assert (listed["items"], listed["unfinished"]) == ([], 1)
    # No connection is held while a model works.
    assert app.state.sessionmaker.kw["bind"].pool.checkedout() <= 1

    gate.open.set()
    await ended(app, first["id"])
    done = (await look_up(client, harness, key, first["id"])).json()
    assert (done["status"], done["output"], done["error"]) == ("completed", "Héllo\0", None)
    assert (done["input_tokens"], done["output_tokens"]) == (20, 5)
    assert done["duration_ms"] is not None
    listed = (await ada.http.get(runs)).json()
    [run] = listed["items"]
    assert (run["id"], run["stage"], run["model_calls"]) == (first["id"], "production", 1)
    assert run["access_key_id"] and listed["unfinished"] == 0
    trace = (await ada.http.get(f"{runs}/{first['id']}")).json()
    assert trace["content"] is None and len(trace["spans"]) > 1


async def test_a_run_that_fails_says_so(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up, reliability={"failure_message": "Later."})
    ollama.script = [httpx.Response(400, json={"error": "no"})]
    run_id = (await background(client, harness, key))["id"]
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["failure_message"], done["output"]) == ("failed", "Later.", None)
    assert done["error"]["code"] == "request_refused"


async def test_it_cannot_be_streamed(sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama):
    _, harness, key = await released(sign_up)
    refused = await ask(client, harness, key, None, background=True, stream=True)
    assert refusal(refused) == (422, "request_invalid")


async def test_what_refuses_a_run_refuses_it_before_it_is_queued(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada = await sign_up()
    empty = await two_revisions(ada)
    key = await secret(ada, empty)
    assert refusal(await ask(client, empty, key, background=True)) == (404, "not_found")

    _, harness, key = await released(sign_up, "bob")
    nothing = await ask(client, harness, key, background=True, values={"user_message": " "})
    assert refusal(nothing) == (422, "message_missing")
    unknown = await ask(client, harness, key, background=True, values={"nobody": "x"})
    assert refusal(unknown) == (422, "values_invalid")
    assert (await ask(client, harness, "tyr_x", background=True)).status_code == 401

    slow = await secret(ada, empty, runs_per_minute=1)
    await release(ada, empty, 1)
    ollama.script = [says("Hello")]
    run_id = (await background(client, empty, slow))["id"]
    assert refusal(await ask(client, empty, slow, background=True)) == (429, "rate_limited")
    await ended(app, run_id)
    async with app.state.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(BackgroundRun)) == 1
        # A refused call may be made again with the same name.
        assert await session.scalar(select(func.count()).select_from(IdempotentCall)) == 0


async def test_only_so_many_may_wait(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    settings = app.state.background_runs._settings
    monkeypatch.setattr(
        app.state.background_runs, "_settings", settings.model_copy(update={"max_waiting_runs": 2})
    )
    _, harness, key = await released(sign_up)
    _, theirs, foreign = await released(sign_up, "eve")
    ollama.script = [says("Hello") for _ in range(4)]
    async with paused(app):
        ids = [(await background(client, harness, key))["id"] for _ in range(2)]
        refused = await ask(client, harness, key, background=True)
        assert refusal(refused) == (429, "too_many_waiting")
        ids.append((await background(client, theirs, foreign))["id"])
    await ended(app, *ids)
    await ended(app, (await background(client, harness, key))["id"])


async def test_the_revision_is_the_one_released_when_it_was_started(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [says("Hello")]
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        await release(ada, harness, 2)
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["revision"]) == ("completed", 1)


async def test_a_policy_and_a_reviewer_have_their_say(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    held = policy("prohibited_content", then="escalate", terms=["refund"])
    ada, harness, key = await released(sign_up, guardrails={"policies": [held]})
    ollama.script = [says("A refund is due")]
    run_id = (await background(client, harness, key))["id"]
    review = await waiting(ada, ada)
    assert review["by_application"]
    url = f"{ada.ws}/reviews/{review['id']}"
    assert (await ada.http.post(url, json={"approved": True})).is_success
    await ended(app, run_id)
    assert (await look_up(client, harness, key, run_id)).json()["output"] == "A refund is due"


# Who may see it


async def test_only_the_key_that_started_it_finds_it(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, key = await released(sign_up)
    other = await ada.create_harness(config=config())
    await release(ada, other, 1)
    _, theirs, foreign = await released(sign_up, "eve")
    ollama.script = [says("Hello")]
    others = [
        (harness, await secret(ada, harness)),
        (other, await secret(ada, other)),
        (other, key),
        (theirs, foreign),
        (harness, foreign),
    ]
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        for where, who in others:
            assert refusal(await look_up(client, where, who, run_id)) == (404, "not_found")
            assert refusal(await cancel(client, where, who, run_id)) == (404, "not_found")
    await ended(app, run_id)
    for where, who in others:
        assert refusal(await look_up(client, where, who, run_id)) == (404, "not_found")
        assert refusal(await cancel(client, where, who, run_id)) == (404, "not_found")
    assert (await look_up(client, harness, key, run_id)).json()["status"] == "completed"
    url = f"/v1/harnesses/{harness['id']}/runs/{run_id}/cancel"
    assert (await ada.http.post(url)).status_code == 401


# With an Idempotency-Key


async def test_a_repeat_gets_the_same_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello")]
    async with paused(app):
        calls = [ask(client, harness, key, background=True) for _ in range(8)]
        answers = await asyncio.gather(*calls)
        started = [a for a in answers if a.status_code == 202]
        # One that comes between the claim and its answer is asked to come back.
        assert all(refusal(a) == (409, "call_in_progress") for a in answers if a not in started)
        [run_id] = {a.json()["id"] for a in started}
        assert sum("Idempotency-Replayed" not in a.headers for a in started) == 1
        repeat = await ask(client, harness, key, background=True)
        assert (repeat.status_code, repeat.json()["status"]) == (202, "queued")
    await ended(app, run_id)
    repeat = await ask(client, harness, key, background=True)
    assert (repeat.status_code, repeat.json()["id"]) == (202, run_id)
    assert repeat.headers["Idempotency-Replayed"] == "true"
    # As it is by now.
    assert repeat.json() == (await look_up(client, harness, key, run_id)).json()
    assert repeat.json()["output"] == "Hello"
    assert refusal(await ask(client, harness, key)) == (422, "idempotency_key_reused")
    assert len(ollama.asked) == 1

    async with app.state.sessionmaker() as session:
        await session.execute(text("DELETE FROM background_runs"))
        await session.execute(text("DELETE FROM harness_runs"))
        await session.commit()
    repeat = await ask(client, harness, key, background=True)
    assert (repeat.json()["id"], repeat.json()["status"]) == (run_id, "queued")


async def test_a_call_that_lost_its_claim_starts_nothing(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, monkeypatch
):
    """It took so long to check that a repeat was let through meanwhile."""

    async def taken_over(*_) -> bool:
        return False

    monkeypatch.setattr(idempotency.Claim, "keep", taken_over)
    _, harness, key = await released(sign_up)
    refused = await ask(client, harness, key, background=True)
    assert refusal(refused) == (409, "call_in_progress")
    async with app.state.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(BackgroundRun)) == 0


async def test_answers_from_before_there_were_background_runs_still_count(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    seen = []
    hashed = idempotency._hash

    def spy(caller, purpose: str, given: str) -> str:
        seen.append((purpose, given))
        return hashed(caller, purpose, given)

    monkeypatch.setattr(idempotency, "_hash", spy)
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello")]
    await ask(client, harness, key)
    [body] = [json.loads(given) for purpose, given in seen if purpose == "body"]
    assert body == HI | {"history": [], "stream": False}


# Stopping it


async def test_a_run_that_waits_is_stopped(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up, reliability={"failure_message": "Later."})
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        first = await cancel(client, harness, key, run_id)
    assert first.status_code == 200
    stopped = first.json()
    assert (stopped["status"], stopped["error"]["code"]) == ("cancelled", "cancelled")
    assert (stopped["failure_message"], stopped["input_tokens"]) == ("Later.", None)
    assert (await cancel(client, harness, key, run_id)).json() == stopped
    assert (await look_up(client, harness, key, run_id)).json() == stopped
    await asyncio.sleep(0.3)
    assert ollama.asked == []
    [run] = await recorded(app)
    assert (run.status, run.model_calls, run.duration_ms) == ("cancelled", 0, 0)


@pytest.mark.parametrize("elsewhere", [False, True])
async def test_a_run_that_goes_on_is_stopped(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, settings: Settings, elsewhere: bool
):
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    run_id = (await background(client, harness, key))["id"]
    await asyncio.wait_for(gate.asked.wait(), 5)
    if elsewhere:
        # That server does not have the run. The one that does finds out when it renews.
        async with another(settings, app) as (_, http):
            stopped = await cancel(http, harness, key, run_id)
    else:
        stopped = await cancel(client, harness, key, run_id)
    assert stopped.json()["status"] == "cancelled"

    async def complete() -> bool:
        [run] = await recorded(app)
        return run.model_calls == 1

    # What the server that ran it knows is added to the record.
    await until(complete)
    [run] = await recorded(app)
    assert (run.status, run.error_code, run.model) == ("cancelled", "cancelled", "llama3.2")
    assert [s["state"] for s in run.steps][-2:] == ["running", "cancelled"]
    await once(lambda: not app.state.background_runs.queue._tasks)
    assert app.state.runner.full() == [] and gate.calls == 1
    assert (await look_up(client, harness, key, run_id)).json()["status"] == "cancelled"


async def test_a_run_that_was_stopped_stays_so_even_if_its_answer_comes(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, settings, monkeypatch
):
    monkeypatch.setattr(queue, "RENEW_SECONDS", 30)
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello")]
    run_id = (await background(client, harness, key))["id"]
    await asyncio.wait_for(gate.asked.wait(), 5)
    async with another(settings, app) as (_, http):
        stopped = (await cancel(http, harness, key, run_id)).json()
    gate.open.set()
    await once(lambda: not app.state.background_runs.queue._tasks)
    assert (await look_up(client, harness, key, run_id)).json() == stopped
    [run] = await recorded(app)
    # It was going, and nobody kept count.
    assert (run.status, run.model_calls, run.input_tokens) == ("cancelled", None, None)


async def test_what_cannot_be_stopped(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello"), says("Again")]
    ordinary = (await ask(client, harness, key, None)).json()["id"]
    refused = await cancel(client, harness, key, ordinary)
    assert refusal(refused) == (409, "not_in_background")
    missing = await cancel(client, harness, key, str(uuid.uuid4()))
    assert refusal(missing) == (404, "not_found")
    run_id = (await background(client, harness, key))["id"]
    await ended(app, run_id)
    late = await cancel(client, harness, key, run_id)
    assert (late.status_code, late.json()["status"], late.json()["output"]) == (
        200,
        "completed",
        "Again",
    )


# Restarts, crashes and more than one server


async def test_a_restart_in_the_middle_starts_it_again(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, settings: Settings
):
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    async with paused(app):
        async with another(settings, app) as (_, http):
            run_id = (await background(http, harness, key))["id"]
            await asyncio.wait_for(gate.asked.wait(), 5)
        # Stopped in order, so nothing is recorded and nobody has to wait for the work.
        left = await row(app, run_id)
        assert left is not None
        assert (left.owner, left.attempts, left.ended_at) == (None, 0, None)
        assert await recorded(app) == []
        assert (await look_up(client, harness, key, run_id)).json()["status"] == "queued"
        ollama.script = [says("Hello")]
        gate.open.set()
    await ended(app, run_id)
    assert (await look_up(client, harness, key, run_id)).json()["output"] == "Hello"
    [run] = await recorded(app)
    assert (str(run.id), run.status, gate.calls) == (run_id, "completed", 2)


class SlowModel:
    """An Ollama over real HTTP, for a server in another process, that never gets to an answer."""

    def __init__(self) -> None:
        self.asked = asyncio.Event()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
        size = next(
            (int(h.split(":")[1]) for h in head.split("\r\n") if h.startswith("content-length")), 0
        )
        await reader.readexactly(size)
        if "/api/chat" in head.split("\r\n")[0]:
            self.asked.set()
            await reader.read()
        else:
            data = json.dumps(SHOW).encode()
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
            await writer.drain()
        writer.close()


async def test_a_killed_process_leaves_its_run_to_the_next(
    sign_up: SignUp,
    client: AsyncClient,
    app: FastAPI,
    ollama: FakeOllama,
    settings: Settings,
    tmp_path: Path,
):
    _, harness, key = await released(sign_up)
    model = SlowModel()
    listener = await asyncio.start_server(model.handle, "127.0.0.1", 0)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    assert settings.secret_key is not None
    env = {
        **os.environ,
        "TYR_ENVIRONMENT": "test",
        "TYR_DATABASE_URL": DATABASE_URL,
        "TYR_SECRET_KEY": settings.secret_key.get_secret_value(),
        "TYR_OLLAMA_URL": f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}",
    }
    command = [
        sys.executable, "-m", "uvicorn", "tyrantera.app:create_app", "--factory", "--port",
        str(port), "--loop", "tyrantera.core.loop:new_event_loop",
    ]  # fmt: skip
    async with paused(app):
        process = subprocess.Popen(command, cwd=tmp_path, env=env)  # noqa: ASYNC220, S603
        try:
            async with AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as http:

                async def up() -> bool:
                    try:
                        return (await http.get("/readyz")).is_success
                    except httpx.TransportError:
                        return False

                await until(up)
                run_id = (await background(http, harness, key))["id"]
                await asyncio.wait_for(model.asked.wait(), 10)
        finally:
            process.kill()
            process.wait()
            listener.close()
    # It looks as if it still runs, until its process has been silent for a minute.
    await asyncio.sleep(0.3)
    assert (await look_up(client, harness, key, run_id)).json()["status"] == "running"
    assert ollama.asked == []
    ollama.script = [says("Hello")]
    await change(app, heartbeat_at=func.now() - queue.LOST_AFTER - timedelta(seconds=1))
    await ended(app, run_id)
    assert (await look_up(client, harness, key, run_id)).json()["output"] == "Hello"
    [run] = await recorded(app)
    assert str(run.id) == run_id and len(ollama.asked) == 1


async def test_two_servers_run_each_run_once(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, settings: Settings
):
    owners = [await released(sign_up, name) for name in ("ada", "bob", "eve")]
    ollama.script = [says("Hello") for _ in range(30)]
    async with another(settings, app) as (_, http):
        ids = []
        for n in range(30):
            _, harness, key = owners[n % 3]
            to = (client, http)[n % 2]
            ids.append((await background(to, harness, key, values={"user_message": f"#{n}"}))["id"])
        await ended(app, *ids)
    assert sorted(a["messages"][-1]["content"] for a in ollama.asked) == sorted(
        f"#{n}" for n in range(30)
    )
    runs = await recorded(app)
    assert sorted(str(r.id) for r in runs) == sorted(ids)
    assert {r.status for r in runs} == {"completed"}


async def test_a_server_that_lost_the_run_writes_nothing_about_it(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    monkeypatch.setattr(queue, "RENEW_SECONDS", 30)
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Stale")]
    run_id = (await background(client, harness, key))["id"]
    await asyncio.wait_for(gate.asked.wait(), 5)
    other = uuid.uuid4()
    await change(app, owner=other)
    before = await row(app, run_id)
    gate.open.set()
    await once(lambda: not app.state.background_runs.queue._tasks)
    after = await row(app, run_id)
    assert before is not None and after is not None
    assert (after.owner, after.ended_at, after.sealed) == (other, None, before.sealed)
    assert await recorded(app) == []


async def test_a_run_whose_record_failed_runs_again(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    monkeypatch.setattr(queue, "LOST_AFTER", timedelta(seconds=1))
    failures = [OSError("no database")]
    settle = app.state.background_runs._settle

    async def failing(*given, **more) -> None:
        await settle(*given, **more)
        if failures:
            raise failures.pop()

    monkeypatch.setattr(app.state.background_runs, "_settle", failing)
    _, harness, key = await released(sign_up)
    ollama.script = [says("Lost"), says("Kept")]
    run_id = (await background(client, harness, key))["id"]
    await ended(app, run_id)
    assert (await look_up(client, harness, key, run_id)).json()["output"] == "Kept"
    assert len(await recorded(app)) == 1


@pytest.mark.parametrize("how", ["killed", "stopped"])
async def test_a_tool_that_changes_something_is_not_called_twice(
    sign_up: SignUp,
    client: AsyncClient,
    app: FastAPI,
    ollama: FakeOllama,
    server: ToolServer,
    settings: Settings,
    how: str,
):
    server.answers = [(0, "", "")]
    refund = tool(server, "/refund", method="POST", effect="write", timeout_seconds=60)
    ada = await sign_up()
    harness = await ada.create_harness(config=with_tools(refund))
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [asks(("order", {"id": "7"})), says("Never said")]
    async with paused(app):
        async with another(settings, app) as (_, http):
            run_id = (await background(http, harness, key))["id"]
            await once(lambda: server.seen)
            working = await row(app, run_id)
            assert working is not None and working.acted
            if how == "killed":
                # What it leaves behind when it cannot give anything back.
                await change(app, owner=uuid.uuid4())
        if how == "killed":
            await change(app, heartbeat_at=func.now() - queue.LOST_AFTER - timedelta(seconds=1))
        assert await recorded(app) == []
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["error"]["code"]) == ("failed", "interrupted")
    assert "could repeat the change" in done["error"]["message"]
    [run] = await recorded(app)
    assert (run.status, run.error_code, run.model_calls) == ("failed", "interrupted", None)
    assert run.input_tokens is None and run.cost_usd is None
    assert (len(server.seen), len(ollama.asked)) == (1, 1)
    trace = await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/runs/{run_id}")
    assert trace.json()["spans"][0]["failed"]


async def test_reading_twice_is_fine(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, server, settings
):
    server.answers = [(0, "", ""), (200, "Found", "")]
    ada = await sign_up()
    harness = await ada.create_harness(config=with_tools(tool(server, timeout_seconds=60)))
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [asks(("order", {"id": "7"})), asks(("order", {"id": "7"})), says("Found it")]
    async with paused(app), another(settings, app) as (_, http):
        run_id = (await background(http, harness, key))["id"]
        await once(lambda: server.seen)
    await ended(app, run_id)
    assert (await look_up(client, harness, key, run_id)).json()["output"] == "Found it"
    assert len(server.seen) == 2


async def test_what_a_tool_was_about_to_do_stays_undone_when_the_run_is_lost(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, server, monkeypatch
):
    monkeypatch.setattr(queue, "RENEW_SECONDS", 30)
    ada = await sign_up()
    refund = tool(server, "/refund", method="POST", effect="write")
    harness = await ada.create_harness(config=with_tools(refund))
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    gate = Gate(app)
    ollama.script = [asks(("order", {"id": "7"}))]
    run_id = (await background(client, harness, key))["id"]
    await asyncio.wait_for(gate.asked.wait(), 5)
    await change(app, owner=uuid.uuid4())
    gate.open.set()
    await once(lambda: not app.state.background_runs.queue._tasks)
    assert server.seen == [] and await recorded(app) == []
    left = await row(app, run_id)
    assert left is not None and not left.acted


async def test_a_workspace_uses_only_its_own_places(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    _, theirs, foreign = await released(sign_up, "eve")
    most = app.state.runner._max_concurrent
    gate = Gate(app)
    ollama.script = [says("Hello") for _ in range(most + 4)]
    async with paused(app):
        ids = [(await background(client, harness, key))["id"] for _ in range(most + 2)]
        ids.append((await background(client, theirs, foreign))["id"])
    # The other workspace came last and does not wait for the first.
    await once(lambda: gate.calls == most + 1)
    await asyncio.sleep(0.3)
    assert gate.calls == most + 1
    assert refusal(await ask(client, harness, key, None)) == (429, "too_many_runs")
    gate.open.set()
    await ended(app, *ids)
    assert gate.calls == most + 3
    assert app.state.runner.full() == []


# What changed while it waited


async def test_a_revoked_key_ends_what_still_waits(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, _ = await released(sign_up)
    made = (await make(ada, harness)).json()
    async with paused(app):
        run_id = (await background(client, harness, made["secret"]))["id"]
        url = f"{keys_url(ada, harness)}/{made['key']['id']}"
        assert (await ada.http.delete(url)).status_code == 204
    await ended(app, run_id)
    [run] = await recorded(app)
    assert (run.status, run.error_code) == ("cancelled", "access_key_revoked")
    assert ollama.asked == []


async def test_an_archived_harness_does_not_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, key = await released(sign_up)
    url = f"{ada.ws}/harnesses/{harness['id']}"
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        async with app.state.sessionmaker() as session:
            await session.execute(text("UPDATE harnesses SET archived_at = now()"))
            await session.commit()
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["error"]["code"]) == ("failed", "archived")
    # The queue goes on.
    await ada.http.post(f"{url}/unarchive")
    ollama.script = [says("Hello")]
    await ended(app, (await background(client, harness, key))["id"])
    assert len(ollama.asked) == 1


async def test_a_deleted_workspace_takes_its_runs_with_it(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello"), says("Hello")]
    run_id = (await background(client, harness, key))["id"]
    await asyncio.wait_for(gate.asked.wait(), 5)
    async with app.state.sessionmaker() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": ada.workspace_id}
        )
        await session.commit()
    gate.open.set()
    await once(lambda: not app.state.background_runs.queue._tasks)
    assert await row(app, run_id) is None and await recorded(app) == []
    _, theirs, foreign = await released(sign_up, "eve")
    await ended(app, (await background(client, theirs, foreign))["id"])


async def test_a_run_that_waited_a_day_is_not_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        await change(app, created_at=func.now() - idempotency.KEPT - timedelta(minutes=1))
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["error"]["code"]) == ("failed", "waited_too_long")
    assert ollama.asked == []


# What is stored


async def test_input_and_answer_are_encrypted_and_do_not_stay(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("hunter2")]
    said = {"user_message": "s3cret"}
    history = [{"role": "user", "text": "earl1er"}]
    words = ("hunter2", "s3cret", "earl1er", key)
    async with paused(app):
        run_id = (await background(client, harness, key, values=said, history=history))["id"]
        waits = await row(app, run_id)
        stored = await everything_stored(app)
        assert waits is not None and holds(stored, run_id)
        assert not any(holds(stored, w) for w in words)
    await ended(app, run_id)
    done = await row(app, run_id)
    stored = await everything_stored(app)
    assert done is not None and done.sealed and holds(stored, run_id)
    assert not any(holds(stored, w) for w in words)
    # Only the answer is left, and it is what the application gets.
    answer = json.loads(await app.state.background_runs._open(done, "answer"))
    assert answer == (await look_up(client, harness, key, run_id)).json()
    assert answer["output"] == "hunter2"
    # Neither opens as the other, or in another row.
    waits.id = done.id
    for sealed, what in ((waits, "answer"), (done, "input")):
        with pytest.raises(CannotOpen):
            await app.state.background_runs._open(sealed, what)


async def test_after_a_day_only_the_history_is_left(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("One"), says("Two")]
    old = (await background(client, harness, key))["id"]
    await ended(app, old)
    await change(app, ended_at=func.now() - idempotency.KEPT + timedelta(minutes=1))
    assert (await look_up(client, harness, key, old)).json()["output"] == "One"
    await change(app, ended_at=func.now() - idempotency.KEPT - timedelta(seconds=1))
    young = (await background(client, harness, key))["id"]
    await ended(app, young)
    # Gone at once, also before it is swept.
    gone = (await look_up(client, harness, key, old)).json()
    assert (gone["status"], gone["output"]) == ("completed", None)
    sweeping = asyncio.create_task(idempotency.sweep(app.state.sessionmaker))

    async def swept() -> bool:
        return await row(app, old) is None

    await until(swept)
    sweeping.cancel()
    assert (await look_up(client, harness, key, old)).json() == gone
    assert (await look_up(client, harness, key, young)).json()["output"] == "Two"


async def test_a_server_without_a_key_refuses(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    _, harness, key = await released(sign_up)
    monkeypatch.setattr(app.state.background_runs, "_vault", None)
    refused = await ask(client, harness, key, background=True)
    assert refusal(refused) == (409, "no_secret_key")
    ollama.script = [says("Hello")]
    assert (await ask(client, harness, key, "other")).json()["output"] == "Hello"


async def test_a_run_waits_for_a_server_that_has_its_key(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, settings: Settings, monkeypatch
):
    _, harness, key = await released(sign_up)
    runs = app.state.background_runs
    ollama.script = [says("Hello")]
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        monkeypatch.setattr(runs, "_unreadable", set())
        monkeypatch.setattr(runs, "_vault", LocalVault([decode_key(new_key())]))
    await once(lambda: runs._unreadable)
    await asyncio.sleep(0.3)
    left = await row(app, run_id)
    assert left is not None and (left.owner, left.attempts) == (None, 0)
    # A server whose key was replaced opens it with the old one.
    assert settings.secret_key is not None
    changed = settings.model_copy(
        update={
            "secret_key": type(settings.secret_key)(new_key()),
            "old_secret_keys": [settings.secret_key],
        }
    )
    async with another(changed, app) as (_, http):
        await ended(app, run_id)
        assert (await look_up(http, harness, key, run_id)).json()["output"] == "Hello"
    # One that cannot read the answer still knows how the run ended.
    assert (await look_up(client, harness, key, run_id)).json()["output"] is None


async def test_input_that_was_tampered_with_does_not_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    async with paused(app):
        run_id = (await background(client, harness, key))["id"]
        await change(app, sealed=b"x" * 40)
    await ended(app, run_id)
    done = (await look_up(client, harness, key, run_id)).json()
    assert (done["status"], done["error"]["code"]) == ("failed", "input_unreadable")
