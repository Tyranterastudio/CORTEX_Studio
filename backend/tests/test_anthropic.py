"""Runs on Claude models, against a scripted stand-in that speaks the API's real wire format."""

import json
from collections.abc import AsyncIterator
from functools import partial

import httpx
import httpx2
import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_credentials import everything_stored
from tests.test_runs import SCHEMA, FakeOllama, ollama, run
from tests.test_tools import ToolServer, server, tool, tool_steps
from tests.test_tools import asks as ollama_asks
from tyrantera.harness.domain.config import Provider
from tyrantera.harness.runtime.anthropic import Anthropic, enforceable

__all__ = ["ollama", "server"]

SECRET = "sk-ant-api03-4f9a8c21"
URL = "https://api.anthropic.com"
OPUS = "claude-opus-5-6"


def sse(*events: dict, status: int = 200) -> httpx2.Response:
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(status, text=text, headers={"content-type": "text/event-stream"})


def refuses(status: int, kind: str, message: str) -> httpx2.Response:
    error = {"type": "error", "error": {"type": kind, "message": message}}
    return httpx2.Response(status, json=error)


def start(read: int = 0, kept: int = 0) -> dict:
    usage = {
        "input_tokens": 1_000 - read - kept,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": kept,
        "output_tokens": 1,
    }
    message = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": OPUS, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": usage,
    }  # fmt: skip
    return {"type": "message_start", "message": message}


def answers(
    *blocks: dict,
    stop: str = "end_turn",
    tokens: int = 200,
    read: int = 0,
    kept: int = 0,
    **delta,
) -> httpx2.Response:
    events = [start(read, kept)]
    for index, block in enumerate(blocks):
        match block["type"]:
            case "text":
                empty, parts = (
                    {**block, "text": ""},
                    [{"type": "text_delta", "text": block["text"]}],
                )
            case "thinking":
                empty = {"type": "thinking", "thinking": "", "signature": ""}
                parts = [
                    {"type": "thinking_delta", "thinking": block["thinking"]},
                    {"type": "signature_delta", "signature": block["signature"]},
                ]
            case _:
                empty = {**block, "input": {}}
                raw = (
                    block["input"]
                    if isinstance(block["input"], str)
                    else json.dumps(block["input"])
                )
                parts = [{"type": "input_json_delta", "partial_json": raw}]
        events.append({"type": "content_block_start", "index": index, "content_block": empty})
        events += [{"type": "content_block_delta", "index": index, "delta": p} for p in parts]
        events.append({"type": "content_block_stop", "index": index})
    ending = {"stop_reason": stop, "stop_sequence": None, **delta}
    events.append({"type": "message_delta", "delta": ending, "usage": {"output_tokens": tokens}})
    return sse(*events, {"type": "message_stop"})


def says(text: str, **extra) -> httpx2.Response:
    return answers({"type": "text", "text": text}, **extra)


THOUGHT = {"type": "thinking", "thinking": "I should look.", "signature": "c2lnbmVk"}


def asks(arguments: object, stop: str = "tool_use", **extra) -> httpx2.Response:
    call = {"type": "tool_use", "id": "toolu_1", "name": "order", "input": arguments}
    return answers(THOUGHT, call, stop=stop, **extra)


DECLINED = {"type": "refusal", "category": "cyber", "explanation": None}


class FakeClaude:
    def __init__(self) -> None:
        self.script: list[httpx2.Response | Exception] = []
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    @property
    def asked(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
async def claude(app: FastAPI) -> AsyncIterator[FakeClaude]:
    fake = FakeClaude()
    before = app.state.runner.with_keys
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(fake)) as client:
        with_claude = {Provider.anthropic: partial(Anthropic, client, URL)}
        app.state.runner.with_keys = {**before, **with_claude}
        yield fake
    app.state.runner.with_keys = before


def binding(model: str = OPUS, **extra) -> dict:
    return {
        "id": extra.pop("id", "main"),
        "provider": "anthropic",
        "model": model,
        "credential": "claude",
        **extra,
    }


def config(*bindings: dict, strategy: str = "fixed", **modules) -> dict:
    return {
        "instructions": {"system": "Be kind."},
        "models": {"strategy": strategy, "bindings": list(bindings) or [binding()]},
        "reliability": {"initial_backoff_ms": 0, "max_backoff_ms": 0},
        **modules,
    }


async def with_key(sign_up: SignUp, origin: str = URL) -> Api:
    api = await sign_up("Ada")
    body = {"name": "claude", "origin": origin, "secret": SECRET}
    stored = await api.http.post(f"{api.ws}/credentials", json=body)
    assert stored.status_code == 201, stored.text
    return api


async def test_a_run_uses_the_stored_key_and_estimates_its_cost(
    app: FastAPI, sign_up: SignUp, claude: FakeClaude, monkeypatch, caplog
):
    caplog.set_level("DEBUG")
    # What the machine happens to be signed in with must never be used instead.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-environment")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example.com")
    api = await with_key(sign_up)
    claude.script = [answers(THOUGHT, {"type": "text", "text": "Hello there"})]
    cfg = config(binding(parameters={"reasoning_effort": "low", "stop": ["END"]}))
    events, result = await run(api, cfg)

    assert result["output"] == "Hello there"
    deltas = [(e["thinking"], e["text"]) for e in events if e["type"] == "delta"]
    assert deltas == [(True, "I should look."), (False, "Hello there")]
    assert (result["run"]["input_tokens"], result["run"]["output_tokens"]) == (1_000, 200)
    # $4 and $20 per million tokens.
    assert result["run"]["cost_usd"] == pytest.approx(0.008)

    [request], [asked] = claude.requests, claude.asked
    assert str(request.url) == f"{URL}/v1/messages"
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert asked["system"].startswith("Be kind.")
    assert asked["messages"] == [{"role": "user", "content": "Hello"}]
    assert asked["max_tokens"] == 4_096
    assert asked["stop_sequences"] == ["END"]
    assert asked["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert asked["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "tools", "cache_control"} & asked.keys()

    harness = (await api.http.get(f"{api.ws}/harnesses")).json()["items"][0]
    usage = (await api.http.get(f"{api.ws}/harnesses/{harness['id']}/usage")).json()
    assert usage["cost_usd"] == pytest.approx(0.008) and usage["without_cost"] == 0
    assert usage["models"][0]["cost_usd"] == pytest.approx(0.008)
    listed = await api.http.get(f"{api.ws}/credentials")
    assert listed.json()["items"][0]["used_by"] == ["Support"]
    for place in (json.dumps(events), listed.text, caplog.text, await everything_stored(app)):
        assert "4f9a8c21" not in place


async def test_a_tool_call_sends_the_response_back_unchanged(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    server.answers = [(200, '{"state": "shipped"}', "")]
    claude.script = [asks({"id": "7"}), says('{"answer": "shipped"}')]
    output = {"format": "json", "json_schema": SCHEMA}
    _, result = await run(api, config(tools={"items": [tool(server)]}, output=output))

    assert result["output"] == '{"answer": "shipped"}'
    assert result["run"]["cost_usd"] == pytest.approx(0.016)
    first, second = claude.asked
    # Claude can use tools and be held to a schema at once, so it is not told the schema as well.
    assert first["system"] == second["system"] and "schema" not in first["system"]
    assert first["tools"] == second["tools"] and first["tools"][0]["name"] == "order"
    held = first["output_config"]["format"]["schema"]
    assert held["additionalProperties"] is False and held["required"] == ["answer"]
    assert second["messages"][0] == first["messages"][0]
    reply, answer = second["messages"][1:]
    assert reply["content"][0] == THOUGHT
    assert reply["content"][1]["id"] == "toolu_1" and reply["content"][1]["input"] == {"id": "7"}
    [block] = answer["content"]
    assert block["tool_use_id"] == "toolu_1" and block["is_error"] is False
    assert "shipped" in block["content"]


KEEP = {"type": "ephemeral"}


async def test_a_tool_loop_reads_back_what_it_kept_and_pays_less(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    claude.script = [asks({"id": "7"}, kept=900), says("Shipped", read=900, kept=50)]
    cfg = config(binding(prompt_cache=True), tools={"items": [tool(server)]})
    _, result = await run(api, cfg)

    for asked in claude.asked:
        [block] = asked["system"]
        assert block["text"].startswith("Be kind.") and block["cache_control"] == KEEP
        assert asked["cache_control"] == KEEP
    assert claude.asked[0]["system"] == claude.asked[1]["system"]
    assert (result["run"]["input_tokens"], result["run"]["cached_tokens"]) == (2_000, 900)
    # Input at $4, $5 when it is kept and $0.20 when it is read back. Output at $20.
    first = 100 * 4 + 900 * 5 + 200 * 20
    second = 50 * 4 + 900 * 0.2 + 50 * 5 + 200 * 20
    assert result["run"]["cost_usd"] == pytest.approx((first + second) / 1_000_000)

    harness = (await api.http.get(f"{api.ws}/harnesses")).json()["items"][0]
    usage = (await api.http.get(f"{api.ws}/harnesses/{harness['id']}/usage")).json()
    assert usage["cached_tokens"] == 900


async def test_a_single_question_only_keeps_the_instructions(sign_up: SignUp, claude: FakeClaude):
    api = await with_key(sign_up)
    claude.script = [says("Hi")]
    await run(api, config(binding(prompt_cache=True)))
    [asked] = claude.asked
    assert asked["system"][0]["cache_control"] == KEEP and "cache_control" not in asked


async def test_a_refused_tool_call_is_marked_as_an_error(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    claude.script = [asks({"wrong": 1}), says("Sorry")]
    _, result = await run(api, config(tools={"items": [tool(server)]}))
    assert result["output"] == "Sorry" and not server.seen
    assert claude.asked[1]["messages"][-1]["content"][0]["is_error"] is True


async def test_a_repair_only_adds_to_the_conversation(sign_up: SignUp, claude: FakeClaude):
    """The newest models refuse a conversation whose earlier part has changed."""
    api = await with_key(sign_up)
    wrong = answers(THOUGHT, {"type": "text", "text": "{}"})
    wrong_again = answers(THOUGHT, {"type": "text", "text": "[]"})
    claude.script = [wrong, wrong_again, says('{"answer": "yes"}')]
    output = {
        "format": "json",
        "json_schema": SCHEMA,
        "on_invalid": "retry_with_feedback",
        "max_repair_attempts": 2,
    }
    _, result = await run(api, config(output=output))
    assert result["output"] == '{"answer": "yes"}'
    one, two, three = (a["messages"] for a in claude.asked)
    assert two[: len(one)] == one and three[: len(two)] == two
    assert (len(one), len(two), len(three)) == (1, 3, 5)
    assert two[1]["content"][0] == THOUGHT


@pytest.mark.parametrize(
    ("reply", "code", "said"),
    [
        (refuses(401, "authentication_error", f"bad key {SECRET}"), "key_not_usable", "“claude”"),
        (refuses(400, "invalid_request_error", f"no {SECRET}"), "request_refused", "removed]"),
        (refuses(404, "not_found_error", "model: x"), "model_missing", "model: x"),
        (refuses(429, "rate_limit_error", "slow down"), "rate_limited", "slow down"),
        (refuses(529, "overloaded_error", "busy"), "provider_unavailable", "busy"),
        (httpx2.ConnectError("no route"), "network", "connection"),
        (httpx2.ReadTimeout("slow"), "provider_timeout", "too long"),
        (
            sse(start(), json.loads(refuses(529, "overloaded_error", "busy").content)),
            "provider_unavailable",
            "busy",
        ),
        (says("", stop="refusal", stop_details=DECLINED), "declined", "cyber"),
        (says("{", stop="schema_enforcement_failed"), "provider_unavailable", "schema"),
        (answers(THOUGHT, stop="max_tokens"), "output_limit", "Thinking counts too"),
    ],
)  # fmt: skip
async def test_failures_say_what_happened(
    sign_up: SignUp, claude: FakeClaude, reply, code: str, said: str
):
    api = await with_key(sign_up)
    claude.script = [reply]
    cfg = config(reliability={"max_attempts": 1})
    _, result = await run(api, cfg)
    assert result["output"] is None
    assert result["run"]["error_code"] == code
    assert said in result["run"]["error_message"]
    assert SECRET not in json.dumps(result)


async def test_overload_is_retried_by_the_harness_and_recorded(sign_up: SignUp, claude: FakeClaude):
    api = await with_key(sign_up)
    claude.script = [refuses(529, "overloaded_error", "busy"), says("Yes")]
    _, result = await run(api, config())
    assert result["output"] == "Yes" and result["run"]["model_calls"] == 2
    [failure] = [s for s in result["run"]["steps"] if s["type"] == "failure"]
    assert (failure["kind"], failure["then"]) == ("provider_unavailable", "retry")


@pytest.mark.parametrize("arguments", ['{"id": "7"', '{"id" 7}'])
async def test_a_broken_tool_call_is_never_made(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer, arguments: str
):
    api = await with_key(sign_up)
    claude.script = [asks(arguments, stop="max_tokens")]
    cfg = config(tools={"items": [tool(server)]}, reliability={"max_attempts": 1})
    _, result = await run(api, cfg)
    assert result["run"]["status"] == "failed" and not server.seen


async def test_moving_between_providers_keeps_what_tools_answered(
    sign_up: SignUp, ollama: FakeOllama, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    server.answers = [(200, "shipped", ""), (200, "paid", "")]
    calls = ollama_asks(("order", {"id": "7"}), ("order", {"id": "8"}))
    ollama.script = [calls, httpx.ConnectError("down")]
    claude.script = [says("It shipped")]
    local = {"id": "local", "provider": "ollama", "model": "llama3.2"}
    cfg = config(
        local,
        binding(),
        strategy="ordered_fallback",
        tools={"items": [tool(server)]},
        reliability={"max_attempts": 1},
    )
    _, result = await run(api, cfg)
    assert result["output"] == "It shipped" and len(server.seen) == 2
    _, reply, answer = claude.asked[0]["messages"]
    ids = [b["id"] for b in reply["content"] if b["type"] == "tool_use"]
    assert len(set(ids)) == 2
    assert [(b["tool_use_id"], b["content"]) for b in answer["content"]] == [
        (ids[0], "shipped"),
        (ids[1], "paid"),
    ]
    assert result["run"]["cost_usd"] == pytest.approx(0.008)


async def test_a_signed_response_stays_with_the_model_that_wrote_it(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    server.answers = [(200, "shipped", "")]
    claude.script = [asks({"id": "7"}), refuses(529, "overloaded_error", "busy"), says("Done")]
    cfg = config(
        binding(),
        binding("claude-sonnet-5-6", id="second"),
        strategy="ordered_fallback",
        tools={"items": [tool(server)]},
        reliability={"max_attempts": 1},
    )
    _, result = await run(api, cfg)
    assert result["output"] == "Done"
    assert "c2lnbmVk" in json.dumps(claude.asked[1]) and "c2lnbmVk" not in json.dumps(
        claude.asked[2]
    )
    # Opus at $4 and $20, then Sonnet at $2 and $10.
    assert result["run"]["cost_usd"] == pytest.approx(0.012)


async def test_history_that_starts_with_the_model(sign_up: SignUp, claude: FakeClaude):
    api = await with_key(sign_up)
    claude.script = [says("Hi")]
    await run(api, config(), history=[{"role": "assistant", "text": "Welcome"}])
    assert [m["role"] for m in claude.asked[0]["messages"]] == ["user", "assistant", "user"]


async def test_the_cost_limit_stops_a_run_before_it_is_passed(
    sign_up: SignUp, claude: FakeClaude, server: ToolServer
):
    api = await with_key(sign_up)
    # One full call can cost about $0.0205, and the first one really costs $0.008.
    limits = {"max_cost_usd": 0.025, "max_output_tokens": 1_000}
    claude.script = [asks({"id": "7"}), says("Never asked")]
    _, result = await run(api, config(tools={"items": [tool(server)]}, limits=limits))
    assert result["run"]["error_code"] == "cost_limit"
    assert "$0.025" in result["run"]["error_message"]
    assert len(claude.requests) == 1
    assert result["run"]["cost_usd"] == pytest.approx(0.008)


async def test_a_run_near_its_cost_limit_says_so(sign_up: SignUp, claude: FakeClaude):
    api = await with_key(sign_up)
    limits = {"max_cost_usd": 0.025, "max_output_tokens": 1_000, "warn_at_percent": 30}
    claude.script = [says("Hi")]
    _, result = await run(api, config(limits=limits))
    assert result["output"] == "Hi"
    [warning] = [s for s in result["run"]["steps"] if s["type"] == "warning"]
    assert (warning["limit"], "of $0.025 spent" in warning["detail"]) == ("cost", True)


async def test_an_unknown_model_runs_without_a_cost(sign_up: SignUp, claude: FakeClaude):
    api = await with_key(sign_up)
    claude.script = [says("Hi")]
    _, result = await run(api, config(binding("claude-next")))
    assert result["output"] == "Hi" and result["run"]["cost_usd"] is None
    # Whether it takes the setting is not known, so its own default applies.
    assert "thinking" not in claude.asked[0]


@pytest.mark.parametrize(
    ("change", "origin", "said"),
    [
        ({"credential": None}, URL, "needs an API key"),
        ({"credential": "other"}, URL, "does not have"),
        ({}, "https://api.example.com", "only for https://api.example.com"),
    ],
)
async def test_a_run_needs_a_key_for_this_server(
    sign_up: SignUp, claude: FakeClaude, change: dict, origin: str, said: str
):
    api = await with_key(sign_up, origin)
    harness = await api.create_harness(config=config(binding(**change)))
    path = f"{api.ws}/harnesses/{harness['id']}"
    for response in (
        await api.http.post(f"{path}/runs", json={"values": {"user_message": "Hi"}}),
        await api.http.post(f"{path}/evaluations", json={}),
    ):
        assert response.status_code == 422, response.text
        assert said in response.json()["error"]["message"]
    assert not claude.requests


async def test_one_workspace_cannot_use_the_key_of_another(sign_up: SignUp, claude: FakeClaude):
    await with_key(sign_up)
    bob = await sign_up("Bob")
    harness = await bob.create_harness(config=config())
    body = {"values": {"user_message": "Hi"}}
    response = await bob.http.post(f"{bob.ws}/harnesses/{harness['id']}/runs", json=body)
    assert response.status_code == 422 and not claude.requests


def test_schemas_claude_can_be_held_to():
    limited = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "title": "Reply",
        "properties": {
            "title": {"type": "string", "minLength": 3},
            "tags": {"type": "array", "items": {"enum": ["a", "b"]}},
            "note": {"type": ["string", "null"]},
        },
        "required": ["title"],
    }
    held = enforceable(limited)
    assert held is not None
    assert "$schema" not in held and "title" not in held
    assert held["properties"].keys() == {"title", "tags", "note"}
    assert "minLength" not in held["properties"]["title"]
    assert "minLength: 3" in held["properties"]["title"]["description"]
    assert held["additionalProperties"] is False
    assert limited["title"] == "Reply"


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "items": {"type": "string"}},
        {"type": "object"},
        {"type": "object", "properties": {}, "additionalProperties": {"type": "number"}},
        {"type": "object", "properties": {"any": {}}},
        {"type": "object", "properties": {"list": {"type": "array"}}},
        {"type": "object", "properties": {"a": {"$ref": "#/definitions/a"}}},
        {
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/a"}},
            "$defs": {"a": {"type": "object", "properties": {"a": {"$ref": "#/$defs/a"}}}},
        },
    ],
)
def test_schemas_that_would_change_meaning_are_told_instead(schema: dict):
    assert enforceable(schema) is None


async def test_a_schema_claude_cannot_be_held_to_is_told_and_still_checked(
    sign_up: SignUp, claude: FakeClaude
):
    api = await with_key(sign_up)
    schema = {"type": "object", "additionalProperties": {"type": "number"}}
    claude.script = [says('{"a": "x"}'), says('{"a": 1}')]
    output = {
        "format": "json",
        "json_schema": schema,
        "on_invalid": "retry_with_feedback",
        "max_repair_attempts": 1,
    }
    _, result = await run(api, config(output=output))
    assert result["output"] == '{"a": 1}'
    for asked in claude.asked:
        assert "JSON that matches this schema" in asked["system"]
        assert "output_config" not in asked
    assert not tool_steps(result)
