"""What people, the history and the logs get when something around a run breaks."""

import asyncio
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests import test_anthropic as anthropic
from tests import test_model_apis as apis
from tests.conftest import DATABASE_URL, SignUp
from tests.test_access_keys import release, secret
from tests.test_anthropic import claude
from tests.test_model_apis import api_server
from tests.test_runs import FakeOllama, config, ndjson, ollama, run, says
from tests.test_tools import ToolServer, asks, server, tool
from tyrantera.app import create_app
from tyrantera.core.config import Settings
from tyrantera.core.db import make_engine
from tyrantera.core.logging import JsonFormatter
from tyrantera.harness.runtime import runner as runner_module
from tyrantera.harness.runtime.runner import Runner

__all__ = ["api_server", "claude", "ollama", "server"]

HALF = "\ud83d"


def failures(result: dict) -> list[tuple[str, str]]:
    return [(s["kind"], s["then"]) for s in result["run"]["steps"] if s["type"] == "failure"]


# Model servers


async def test_half_a_character_does_not_lose_the_run(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up()
    ollama.script = [says(f"Hi {HALF}!")]
    events, result = await run(ada, config())
    assert result["output"] == "Hi \N{REPLACEMENT CHARACTER}!"
    assert "".join(e["text"] for e in events if e["type"] == "delta") == result["output"]


async def test_an_error_that_cannot_be_stored_is_still_recorded(
    sign_up: SignUp, ollama: FakeOllama
):
    ollama.script = [ndjson({"error": f"bad\0 {HALF}"}, status=400)]
    _, result = await run(await sign_up(), config())
    assert result["recorded"]
    assert result["run"]["error_message"] == "Ollama said: bad\N{REPLACEMENT CHARACTER} " + (
        "\N{REPLACEMENT CHARACTER}"
    )


async def test_half_a_character_in_a_tool_call(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ollama.script = [asks(("order", {"id": f"7{HALF}"})), says("Done")]
    _, result = await run(await sign_up(), config(tools={"items": [tool(server)]}))
    assert result["output"] == "Done"
    assert server.seen[0]["target"] == "/orders/7%EF%BF%BD"


@pytest.mark.parametrize(
    "part",
    [
        {"message": {"content": 7}},
        {"message": {"content": ["x"]}},
        {"message": {"content": "x"}, "done": True, "eval_count": "lots"},
    ],
)
async def test_an_answer_of_the_wrong_kind_is_retried(
    sign_up: SignUp, ollama: FakeOllama, part: dict
):
    ollama.script = [ndjson(part), says("Yes")]
    _, result = await run(await sign_up(), config())
    assert result["output"] == "Yes"
    assert failures(result) == [("provider_unavailable", "retry")]


async def test_a_compatible_server_that_counts_in_words(
    sign_up: SignUp, api_server: apis.FakeServer
):
    usage = {"choices": [], "usage": {"prompt_tokens": "many"}}
    end = {"choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}]}
    api_server.script = [apis.sse(end, usage), apis.chats({"content": "Yes"})]
    cfg = config()
    cfg["models"]["bindings"] = [
        {"id": "m0", "provider": "openai_compatible", "model": "x", "base_url": apis.GATEWAY}
    ]
    _, result = await run(await sign_up(), cfg)
    assert result["output"] == "Yes"
    assert failures(result) == [("provider_unavailable", "retry")]


def broken(name: str):
    whole = anthropic.says("Half an answer")
    events = [e for e in whole.text.split("\n\n") if e]
    match name:
        case "empty":
            lines: list[str] = []
        case "stops halfway":
            lines = events[:3]
        case "starts in the middle":
            lines = events[2:]
        case _:
            raise ValueError(name)
    return anthropic.httpx2.Response(
        200,
        text="".join(f"{e}\n\n" for e in lines),
        headers={"content-type": "text/event-stream"},
    )


@pytest.mark.parametrize("name", ["empty", "stops halfway", "starts in the middle"])
async def test_a_broken_claude_stream_is_never_an_answer(
    sign_up: SignUp, claude: anthropic.FakeClaude, name: str
):
    ada = await anthropic.with_key(sign_up)
    claude.script = [broken(name), anthropic.says("Yes")]
    _, result = await run(ada, anthropic.config())
    assert result["output"] == "Yes"
    assert failures(result) == [("provider_unavailable", "retry")]


# The history


async def test_a_database_that_hangs_does_not_hold_the_answer(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(runner_module, "RECORD_SECONDS", 0.2)
    ada = await sign_up()
    harness = await ada.create_harness(config=config())
    ollama.script = [says("Hello")]
    async with app.state.sessionmaker() as other:
        await other.execute(text("LOCK TABLE harness_runs IN ACCESS EXCLUSIVE MODE"))
        async with asyncio.timeout(10):
            answer = await ada.http.post(
                f"{ada.ws}/harnesses/{harness['id']}/runs",
                json={"values": {"user_message": "Hello"}},
            )
    result = json.loads(answer.text.splitlines()[-1])
    assert (result["output"], result["recorded"]) == ("Hello", False)


async def test_stopping_the_server_waits_for_a_record_being_written(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    runner: Runner = app.state.runner
    write, writing, written = runner._record, asyncio.Event(), []

    async def slowly(*given) -> bool:
        writing.set()
        await asyncio.sleep(0.2)
        written.append(await write(*given))
        return written[-1]

    monkeypatch.setattr(runner, "_record", slowly)
    ada = await sign_up()
    harness = await ada.create_harness(config=config())
    ollama.script = [says("Hello")]
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    asked = asyncio.create_task(ada.http.post(url, json={"values": {"user_message": "Hello"}}))
    await writing.wait()
    await runner.stop()
    assert written == [True]
    await asked


async def test_a_run_that_crashes_keeps_its_duration(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI
):
    class Broken:
        async def stream(self, request):
            await asyncio.sleep(0.05)
            raise ZeroDivisionError
            yield

    app.state.runner.providers = {"ollama": Broken()}
    _, result = await run(await sign_up(), config())
    assert result["run"]["error_code"] == "internal_error"
    # Clocks tick in steps of 16 ms on Windows, so this can come out a little short.
    assert result["run"]["duration_ms"] >= 25


# The database


@pytest.fixture
async def without_database() -> AsyncIterator[AsyncClient]:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+psycopg://someone:hunter2@127.0.0.1:1/gone",
    )
    app = create_app(settings)

    @app.get("/broken")
    async def broken_route() -> None:
        raise ZeroDivisionError

    transport = ASGITransport(app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as http,
    ):
        yield http


async def test_the_server_starts_and_says_the_database_is_away(
    without_database: AsyncClient, caplog: pytest.LogCaptureFixture
):
    logging.getLogger().addHandler(caplog.handler)
    caplog.handler.setFormatter(JsonFormatter())
    assert (await without_database.get("/healthz")).status_code == 200
    login = {"email": "ada@example.com", "password": "correct horse battery"}
    for answer in (
        await without_database.get("/readyz"),
        await without_database.post("/v1/auth/login", json=login),
    ):
        assert answer.status_code == 503
        assert answer.json()["error"]["code"] == "database_unavailable"
        assert answer.headers["X-Request-Id"]
    logged = [json.loads(line) for line in caplog.text.splitlines() if line.startswith("{")]
    [cause] = [
        e
        for e in logged
        if e["message"] == "database unavailable"
        and e["request_id"] == answer.headers["X-Request-Id"]
    ]
    assert "connection" in cause["error"]
    assert "hunter2" not in caplog.text and "ada@" not in caplog.text


async def test_an_unexpected_error_names_the_request_it_logs(
    without_database: AsyncClient, caplog: pytest.LogCaptureFixture
):
    logging.getLogger().addHandler(caplog.handler)
    caplog.handler.setFormatter(JsonFormatter())
    answer = await without_database.get("/broken")
    assert answer.status_code == 500
    logged = [json.loads(line) for line in caplog.text.splitlines() if line.startswith("{")]
    [error] = [e for e in logged if e["message"] == "unhandled error"]
    assert error["request_id"] == answer.headers["X-Request-Id"]


# The logs


async def test_a_failed_query_does_not_show_its_values(_schema: None):
    engine = make_engine(DATABASE_URL)
    with pytest.raises(DBAPIError) as raised:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT :given FROM missing"), {"given": "s3cret"})
    await engine.dispose()
    assert "s3cret" not in str(raised.value)


async def test_what_a_tool_is_sent_is_not_logged(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, caplog: pytest.LogCaptureFixture
):
    logging.getLogger().addHandler(caplog.handler)
    ollama.script = [asks(("order", {"id": "s3cret"})), says("Done")]
    _, result = await run(await sign_up(), config(tools={"items": [tool(server)]}))
    assert result["output"] == "Done"
    assert "s3cret" in server.seen[0]["target"]
    assert "s3cret" not in caplog.text


# Stopping


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM to send")
async def test_the_image_stops_with_a_run_in_progress_and_records_it(
    sign_up: SignUp, tmp_path: Path
):
    """Starts the server with the command in the Dockerfile."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        if b"/api/chat" in head:
            await reader.read()  # Never answers, until the other side hangs up.
        else:
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 2\r\n\r\n{}")
        writer.close()

    model = await asyncio.start_server(handle, "127.0.0.1", 0)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    backend = Path(__file__).parent.parent
    dockerfile = (backend.parent / "Dockerfile").read_text().replace("\\\n", "")
    command = json.loads(re.findall(r"^CMD (.+)$", dockerfile, re.M)[-1])
    command[command.index("--port") + 1] = str(port)
    env = os.environ | {
        "TYR_DATABASE_URL": DATABASE_URL,
        "TYR_OLLAMA_URL": f"http://127.0.0.1:{model.sockets[0].getsockname()[1]}",
    }
    ada = await sign_up()
    harness = await ada.create_harness(config=config())
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    log = tmp_path / "log"
    with log.open("w") as out:
        process = subprocess.Popen(  # noqa: ASYNC220, S603
            [sys.executable, "-m", *command], cwd=backend, env=env, stdout=out, stderr=out
        )
    call = {
        "url": f"/v1/harnesses/{harness['id']}/runs",
        "json": {"values": {"user_message": "Hi"}},
        "headers": {"Authorization": f"Bearer {key}"},
    }
    runs = f"{ada.ws}/harnesses/{harness['id']}/runs"
    try:
        async with AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as http:
            async with asyncio.timeout(20):
                while True:
                    try:
                        await http.get("/healthz")
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.1)
            with pytest.raises(httpx.ReadTimeout):
                await http.post(**call, timeout=1)
            async with asyncio.timeout(10):
                while True:
                    if '"status": 499' in log.read_text():
                        break
                    await asyncio.sleep(0.1)
            asked = asyncio.create_task(http.post(**call, timeout=30))
            await asyncio.sleep(1)
            process.send_signal(signal.SIGTERM)
            await asyncio.to_thread(process.wait, 15)
            await asyncio.wait({asked})
            asked.exception()
    finally:
        process.kill()
        model.close()
    items = (await ada.http.get(runs)).json()["items"]
    assert [r["status"] for r in items] == ["cancelled", "cancelled"]
