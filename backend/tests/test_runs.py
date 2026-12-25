"""Runs against a scripted stand-in for Ollama, speaking its real wire format."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

from tests.conftest import Api, SignUp
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.runtime.ollama import Ollama, make_client
from tyrantera.harness.runtime.output import check
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare, run_blockers

SHOW = {"model_info": {"general.architecture": "llama", "llama.context_length": 8_192}}
Reply = Callable[[dict], httpx.Response]


def ndjson(*parts: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text="".join(json.dumps(p) + "\n" for p in parts))


def says(text: str, reason: str = "stop") -> httpx.Response:
    half = len(text) // 2
    return ndjson(
        {"message": {"role": "assistant", "content": text[:half]}, "done": False},
        {"message": {"role": "assistant", "content": text[half:]}, "done": False},
        {"message": {"content": ""}, "done": True, "done_reason": reason}
        | {"prompt_eval_count": 20, "eval_count": 5},
    )


class FakeOllama:
    """Answers chat requests from a script, in order, and keeps what it was asked."""

    def __init__(self) -> None:
        self.script: list[httpx.Response | Exception] = []
        self.asked: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            details = {"parameter_size": "3.2B", "quantization_level": "Q4_K_M"}
            model = {"name": "llama3.2:latest", "size": 2_019_393_189, "details": details}
            return httpx.Response(200, json={"models": [model]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json=SHOW)
        self.asked.append(json.loads(request.content))
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
async def ollama(app: FastAPI) -> AsyncIterator[FakeOllama]:
    fake = FakeOllama()
    before = app.state.ollama, app.state.runner.providers
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake), base_url="http://ollama")
    app.state.ollama = Ollama(client)
    app.state.runner.providers = {"ollama": app.state.ollama}
    yield fake
    app.state.ollama, app.state.runner.providers = before
    await client.aclose()


def config(models: tuple[str, ...] = ("llama3.2",), strategy: str = "fixed", **modules) -> dict:
    bindings = [{"id": f"m{i}", "provider": "ollama", "model": m} for i, m in enumerate(models)]
    return {
        "instructions": {"system": "Be kind."},
        "models": {"strategy": strategy, "bindings": bindings},
        "reliability": {"initial_backoff_ms": 0, "max_backoff_ms": 0},
        **modules,
    }


SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}


async def run(ada: Api, cfg: dict, **body) -> tuple[list[dict], dict]:
    harness = await ada.create_harness(config=cfg)
    body.setdefault("values", {"user_message": "Hello"})
    response = await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/runs", json=body)
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "result"
    listed = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/runs")).json()["items"]
    assert listed == [events[-1]["run"]]
    return events, events[-1]


async def test_a_run_streams_records_and_returns_the_answer(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says("Hello there")]
    events, result = await run(
        await sign_up("Ada"), config(), history=[{"role": "user", "text": "Earlier"}]
    )
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "Hello there"
    assert result["output"] == "Hello there"
    assert result["run"]["status"] == "completed"
    assert (result["run"]["input_tokens"], result["run"]["output_tokens"]) == (20, 5)
    states = [s["state"] for s in result["run"]["steps"]]
    assert states == ["assembling_context", "routing", "running", "completed"]

    [asked] = ollama.asked
    assert [m["role"] for m in asked["messages"]] == ["system", "user", "user"]
    assert asked["messages"][0]["content"].startswith("Be kind.")
    assert asked["messages"][-1]["content"] == "Hello"
    # Ollama drops the start of a long prompt unless it is told how much room to make.
    assert asked["options"] == {"num_ctx": 8_192, "num_predict": 4_096}
    assert "format" not in asked and "think" not in asked


async def test_no_prompt_or_response_text_is_stored(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says('{"answer": "hunter2"}'), says('{"hunter2": 1}')]
    output = {"format": "json", "json_schema": SCHEMA}
    ada = await sign_up("Ada")
    _, good = await run(ada, config(output=output), values={"user_message": "s3cret"})
    _, bad = await run(ada, config(output=output), values={"user_message": "s3cret"})
    assert good["output"] == '{"answer": "hunter2"}'
    assert bad["run"]["error_code"] == "output_invalid"
    stored = json.dumps([good["run"], bad["run"]])
    assert "hunter2" not in stored and "s3cret" not in stored


async def test_retries_are_recorded_even_when_they_work(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [httpx.ConnectError("down"), ndjson({"error": "out of memory"}), says("Yes")]
    events, result = await run(await sign_up("Ada"), config())
    assert result["output"] == "Yes"
    failures = [s for s in result["run"]["steps"] if s["type"] == "failure"]
    assert [(f["kind"], f["then"]) for f in failures] == [
        ("network", "retry"),
        ("provider_unavailable", "retry"),
    ]
    assert sum(e["type"] == "reset" for e in events) == 2
    assert result["run"]["model_calls"] == 3


async def test_permanent_errors_are_not_retried(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [ndjson({"error": "model 'x' not found"}, status=404)]
    reliability = {"failure_message": "Please try later."}
    _, result = await run(await sign_up("Ada"), config(reliability=reliability))
    assert result["run"]["status"] == "failed"
    assert result["run"]["error_code"] == "model_missing"
    assert result["failure_message"] == "Please try later."
    assert len(ollama.asked) == 1


async def test_fallback_uses_the_next_model(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [ndjson({"error": "gone"}, status=404), says("From b")]
    _, result = await run(await sign_up("Ada"), config(("a", "b"), "ordered_fallback"))
    assert (result["output"], result["run"]["model"]) == ("From b", "b")
    assert [a["model"] for a in ollama.asked] == ["a", "b"]


async def test_an_invalid_response_is_repaired_with_feedback(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says('{"answer": 1}'), says('{"answer": "one"}')]
    output = {
        "format": "json",
        "json_schema": SCHEMA,
        "on_invalid": "retry_with_feedback",
        "max_repair_attempts": 1,
    }
    _, result = await run(await sign_up("Ada"), config(output=output))
    assert result["output"] == '{"answer": "one"}'
    assert ollama.asked[0]["format"] == SCHEMA
    assert '$.answer: does not meet type "string"' in ollama.asked[1]["messages"][-1]["content"]


async def test_the_step_limit_stops_retries(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [httpx.ConnectError("down")] * 5
    _, result = await run(await sign_up("Ada"), config(limits={"max_steps": 2}))
    assert result["run"]["error_code"] == "step_limit"
    assert len(ollama.asked) == 2


class Silent(httpx.AsyncByteStream):
    """A model that never answers."""

    closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        await asyncio.sleep(60)
        yield b""

    async def aclose(self) -> None:
        self.closed = True


async def test_time_limits_stop_a_silent_model(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    attempt = {"attempt_timeout_seconds": 0.1, "max_attempts": 1}
    ollama.script = [httpx.Response(200, stream=Silent())]
    _, result = await run(ada, config(reliability=attempt))
    assert result["run"]["error_code"] == "provider_timeout"

    silent = Silent()
    ollama.script = [httpx.Response(200, stream=silent)]
    _, result = await run(ada, config(limits={"max_wall_clock_seconds": 0.1}))
    assert result["run"]["status"] == "timed_out"
    assert silent.closed


async def test_leaving_stops_the_model_and_is_recorded(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    silent = Silent()
    ollama.script = [httpx.Response(200, stream=silent)]
    request = asyncio.create_task(ada.http.post(url, json={"values": {"user_message": "Hi"}}))
    while not ollama.asked:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)
    for _ in range(300):
        runs = (await ada.http.get(url)).json()["items"]
        if runs:
            break
        await asyncio.sleep(0.01)
    assert runs[0]["status"] == "cancelled"
    assert silent.closed


@pytest.mark.parametrize(
    ("cfg", "code"),
    [
        ({"models": {}}, "models.bindings"),
        (config(tools={"items": [{"name": "t", "description": "d"}]}), "tools.items[0].handler"),
        (
            config(
                guardrails={"policies": [{"id": "p", "kind": "prompt_injection", "stage": "input"}]}
            ),
            "guardrails.policies[0].kind",
        ),
        (
            config(
                output={"format": "json", "json_schema": {"properties": {"a": {"pattern": "x"}}}}
            ),
            "output.json_schema",
        ),
    ],
)
async def test_what_cannot_be_honoured_is_refused(
    sign_up: SignUp, ollama: FakeOllama, cfg: dict, code: str
):
    ada = await sign_up("Ada")
    cfg = {"instructions": {"system": "Hi"}, **cfg}
    harness = await ada.create_harness(config=cfg)
    response = await ada.http.post(
        f"{ada.ws}/harnesses/{harness['id']}/runs", json={"values": {"user_message": "Hi"}}
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert (error["code"], error["details"][0]["path"]) == ("not_runnable", code)
    assert not ollama.asked


async def test_runs_need_a_role_and_a_workspace(sign_up: SignUp, ollama: FakeOllama):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness = await ada.create_harness(config=config())
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    body = {"values": {"user_message": "Hi"}}
    assert (await eve.http.post(url, json=body)).status_code == 404
    assert (await eve.http.get(url)).status_code == 404
    added = await ada.http.post(
        f"{ada.ws}/members", json={"email": "eve@example.com", "role": "viewer"}
    )
    assert added.is_success, added.text
    assert (await eve.http.get(url)).status_code == 200
    assert (await eve.http.post(url, json=body)).status_code == 403


async def test_local_models_are_listed_or_the_reason_is(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI
):
    ada = await sign_up("Ada")
    listed = (await ada.http.get("/v1/models/local")).json()
    assert listed["models"][0]["id"] == "llama3.2:latest"
    async with make_client("http://127.0.0.1:9") as client:
        app.state.ollama = Ollama(client)
        listed = (await ada.http.get("/v1/models/local")).json()
    assert listed["models"] == [] and "not answering" in listed["problem"]


def parsed(**extra) -> HarnessConfig:
    return HarnessConfig.model_validate(config(**extra))


def test_prepare_places_the_conversation_once():
    history = [Turn(role="user", text="One"), Turn(role="assistant", text="Two")]
    plain = prepare(parsed(), {"user_message": "Three"}, history)
    assert [(m.role, m.text) for m in plain.messages[1:]] == [
        ("user", "One"),
        ("assistant", "Two"),
        ("user", "Three"),
    ]
    task = "{{conversation_history}}\n---\n{{user_message}}"
    placed = prepare(
        parsed(instructions={"system": "Hi", "task": task}), {"user_message": "Three"}, history
    )
    assert [m.role for m in placed.messages] == ["system", "user"]
    assert placed.messages[1].text == "User: One\n\nAssistant: Two\n---\nThree"


@pytest.mark.parametrize(
    ("instructions", "values", "code"),
    [
        (
            {"task": "{{retrieved_context}} {{user_message}}"},
            {"user_message": "x"},
            "values_invalid",
        ),
        ({"variables": [{"name": "tier"}]}, {"user_message": "x"}, "values_invalid"),
        ({}, {}, "values_invalid"),
        ({}, {"user_message": " "}, "message_missing"),
        ({}, {"user_message": "x" * 200_000}, "context_too_large"),
    ],
)
def test_prepare_refuses_what_cannot_be_sent(instructions: dict, values: dict, code: str):
    from tyrantera.core.errors import Invalid

    with pytest.raises(Invalid) as refused:
        prepare(parsed(instructions={"system": "Hi", **instructions}), values, [])
    assert refused.value.code == code


def test_optional_values_that_are_absent_leave_nothing_behind():
    instructions = {
        "system": "Hi{{note}}.",
        "variables": [{"name": "note", "required": False}],
    }
    sent = prepare(parsed(instructions=instructions), {"user_message": "x"}, []).messages
    assert sent[0].text.startswith("Hi.")


def test_rules_choose_the_model():
    cfg = parsed(
        models=("a", "b"),
        strategy="rules",
        instructions={"system": "Hi", "variables": [{"name": "tier"}]},
    )
    rule = {"variable": "tier", "operator": "equals", "value": "gold", "use": "m1"}
    cfg = HarnessConfig.model_validate(
        {**cfg.canonical(), "models": {**cfg.canonical()["models"], "rules": [rule]}}
    )
    assert [b.model for b in candidates(cfg, {"tier": "gold"})[0]] == ["b"]
    assert [b.model for b in candidates(cfg, {"tier": "free"})[0]] == ["a"]
    assert run_blockers(cfg) == []


@pytest.mark.parametrize("text", ["", "NaN", '```json\n{"answer": "x"}\n```', "[" * 100_000])
def test_output_that_is_not_json_is_refused(text: str):
    assert check(text, SCHEMA) == ["The response is not valid JSON."]


async def test_an_archived_harness_does_not_run(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    url = f"{ada.ws}/harnesses/{harness['id']}"
    assert (await ada.http.post(f"{url}/archive")).is_success
    response = await ada.http.post(f"{url}/runs", json={"values": {"user_message": "Hi"}})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "archived")


async def test_a_workspace_cannot_start_unlimited_runs(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(app.state.runner, "_max_concurrent", 0)
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    response = await ada.http.post(
        f"{ada.ws}/harnesses/{harness['id']}/runs", json={"values": {"user_message": "Hi"}}
    )
    assert (response.status_code, response.json()["error"]["code"]) == (429, "too_many_runs")
    assert not ollama.asked


async def test_runs_past_their_retention_are_deleted(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    body = {"values": {"user_message": "Hi"}}
    ollama.script = [says("Old"), says("New")]
    await ada.http.post(url, json=body)
    async with app.state.sessionmaker() as session:
        await session.execute(
            update(HarnessRun).values(started_at=datetime.now(UTC) - timedelta(days=400))
        )
        await session.commit()
    await ada.http.post(url, json=body)
    assert len((await ada.http.get(url)).json()["items"]) == 1
