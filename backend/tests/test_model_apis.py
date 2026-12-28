"""Runs on OpenAI, Azure, Gemini and compatible servers, against stand-ins that speak each API's
real wire format. No provider was called to make these."""

import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_credentials import everything_stored
from tests.test_runs import SCHEMA, FakeOllama, ollama, run
from tests.test_tools import ToolServer, server, tool
from tests.test_tools import asks as ollama_asks
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.domain.validation import validate
from tyrantera.harness.runtime.gemini import enforceable
from tyrantera.harness.runtime.network import Network
from tyrantera.harness.runtime.openai import strict
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.harness.runtime.wire import Wire

__all__ = ["ollama", "server"]

SECRET = "sk-live-4f9a8c21"
AZURE = "https://acme.openai.azure.com"
GATEWAY = "https://gateway.example.com/api/v1"


def sse(*events: dict, done: bool = False) -> httpx.Response:
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" * done)
    return httpx.Response(
        200, stream=httpx.ByteStream(text.encode()), headers={"content-type": "text/event-stream"}
    )


def refuses(status: int, error: object) -> httpx.Response:
    return httpx.Response(status, stream=httpx.ByteStream(json.dumps({"error": error}).encode()))


class FakeServer:
    def __init__(self) -> None:
        self.script: list[httpx.Response | Exception] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    @property
    def asked(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
async def api_server(app: FastAPI) -> AsyncIterator[FakeServer]:
    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    fake = FakeServer()
    wire: Wire = app.state.wire
    before = wire._network, wire._transport
    wire._network, wire._transport = Network([], resolve), httpx.MockTransport(fake)
    yield fake
    wire._network, wire._transport = before


# OpenAI's Responses API

THOUGHT = {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "gAAA"}


def responds(*items: dict, status: str = "completed", why: str | None = None) -> httpx.Response:
    events: list[dict] = [{"type": "response.created", "response": {"id": "resp_1"}}]
    for index, item in enumerate(items):
        for part in item.get("content", []):
            if "text" in part:
                delta = {"type": "response.output_text.delta", "delta": part["text"]}
                events.append({**delta, "output_index": index})
        events.append({"type": "response.output_item.done", "output_index": index, "item": item})
    response = {
        "id": "resp_1",
        "status": status,
        "output": list(items),
        "incomplete_details": {"reason": why} if why else None,
        "usage": {"input_tokens": 1_000, "output_tokens": 200, "total_tokens": 1_200},
    }
    return sse(*events, {"type": f"response.{status}", "response": response})


def message(text: str, kind: str = "output_text") -> dict:
    part = {"type": kind, "refusal" if kind == "refusal" else "text": text}
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
        "content": [part],
    }  # fmt: skip


def function_call(arguments: object) -> dict:
    text = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return {
        "id": "fc_1", "type": "function_call", "call_id": "call_x", "name": "order",
        "arguments": text, "status": "completed",
    }  # fmt: skip


# Chat Completions


def chats(*deltas: dict, finish: str = "stop") -> httpx.Response:
    chunks = [{"choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
    end = {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}
    usage = {"choices": [], "usage": {"prompt_tokens": 1_000, "completion_tokens": 200}}
    return sse(*chunks, end, usage, done=True)


def chat_call(arguments: str) -> list[dict]:
    """The arguments arrive in pieces, and only the first piece says which call it is."""
    half = len(arguments) // 2
    first = {"index": 0, "id": "call_x", "type": "function"}
    return [
        {"tool_calls": [{**first, "function": {"name": "order", "arguments": arguments[:half]}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": arguments[half:]}}]},
    ]


# Gemini


def generates(*parts: dict, reason: str = "STOP") -> httpx.Response:
    chunks: list[dict] = [
        {"candidates": [{"content": {"role": "model", "parts": [p]}, "index": 0}]} for p in parts
    ]
    chunks.append(
        {
            "candidates": [{"finishReason": reason, "index": 0}],
            "usageMetadata": {
                "promptTokenCount": 1_000,
                "candidatesTokenCount": 150,
                "thoughtsTokenCount": 50,
            },
        }
    )
    return sse(*chunks)


GEMINI_CALL = {
    "functionCall": {"id": "g1", "name": "order", "args": {"id": "7"}},
    "thoughtSignature": "c2lnbmVk",
}


def binding(provider: str, **extra) -> dict:
    addresses = {"azure": AZURE, "openai_compatible": GATEWAY, "self_hosted": GATEWAY}
    return {
        "id": provider,
        "provider": provider,
        "model": "a-model",
        "credential": "key",
        "base_url": addresses.get(provider),
        **extra,
    }


def config(*bindings: dict, **modules) -> dict:
    strategy = "ordered_fallback" if len(bindings) > 1 else "fixed"
    return {
        "instructions": {"system": "Be kind."},
        "models": {"strategy": strategy, "bindings": list(bindings)},
        "reliability": {"initial_backoff_ms": 0, "max_backoff_ms": 0},
        **modules,
    }


ORIGINS = {
    "openai": "https://api.openai.com",
    "google_gemini": "https://generativelanguage.googleapis.com",
    "azure": AZURE,
    "openai_compatible": "https://gateway.example.com",
    "self_hosted": "https://gateway.example.com",
}


async def with_key(sign_up: SignUp, provider: str, **extra) -> Api:
    api = await sign_up("Ada")
    body = {"name": "key", "origin": ORIGINS[provider], "secret": SECRET, **extra}
    stored = await api.http.post(f"{api.ws}/credentials", json=body)
    assert stored.status_code == 201, stored.text
    return api


SAYS: dict[str, Callable[[str], httpx.Response]] = {
    "openai": lambda text: responds(THOUGHT, message(text)),
    "azure": lambda text: responds(THOUGHT, message(text)),
    "openai_compatible": lambda text: chats({"role": "assistant", "content": text}),
    "self_hosted": lambda text: chats({"role": "assistant", "content": text}),
    "google_gemini": lambda text: generates({"text": text}),
}
SENT = {
    "openai": ("https://api.openai.com/v1/responses", "authorization", f"Bearer {SECRET}"),
    "azure": (f"{AZURE}/openai/v1/responses", "api-key", SECRET),
    "openai_compatible": (f"{GATEWAY}/chat/completions", "authorization", f"Bearer {SECRET}"),
    "self_hosted": (f"{GATEWAY}/chat/completions", "authorization", f"Bearer {SECRET}"),
    "google_gemini": (
        "https://generativelanguage.googleapis.com/v1beta/models/a-model"
        ":streamGenerateContent?alt=sse",
        "x-goog-api-key",
        SECRET,
    ),
}


@pytest.mark.parametrize("provider", SAYS)
async def test_a_run_uses_the_stored_key_and_nothing_repeats_it(
    app: FastAPI, sign_up: SignUp, api_server: FakeServer, provider: str, monkeypatch, caplog
):
    caplog.set_level("DEBUG")
    # What the machine happens to be signed in with must never be used instead.
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "AZURE_OPENAI_API_KEY"):
        monkeypatch.setenv(name, "from-the-environment")
    api = await with_key(sign_up, provider)
    api_server.script = [SAYS[provider]("Hello there")]
    events, result = await run(api, config(binding(provider)))

    assert result["output"] == "Hello there"
    assert [e["text"] for e in events if e["type"] == "delta"] == ["Hello there"]
    assert (result["run"]["input_tokens"], result["run"]["output_tokens"]) == (1_000, 200)
    # These models are not in the registry, so their price is not guessed.
    assert result["run"]["cost_usd"] is None

    url, header, value = SENT[provider]
    [request] = api_server.requests
    assert str(request.url).replace("93.184.216.34", httpx.URL(url).host) == url
    assert request.headers["host"] == httpx.URL(url).host
    assert request.headers[header] == value
    listed = await api.http.get(f"{api.ws}/credentials")
    assert listed.json()["items"][0]["used_by"] == ["Support"]
    for place in (json.dumps(events), listed.text, caplog.text, await everything_stored(app)):
        assert "4f9a8c21" not in place


@pytest.mark.parametrize(
    ("provider", "model", "details", "cost"),
    [
        # 600 read from the cache at $0.10, none written, 400 at $2, and 200 out at $10.
        ("openai", "gpt-6.2-sol", {"cached_tokens": 600, "cache_write_tokens": 0}, 0.00286),
        # Before the prompt is long enough to be kept, nothing can have been written.
        ("openai", "gpt-6.2-sol", None, 0.004),
        # 600 read from the cache at $0.20, 400 at $2, and 200 out at $12.
        ("google_gemini", "gemini-3.1-pro-preview", 600, 0.00332),
    ],
)
async def test_a_listed_model_has_a_cost_and_its_cached_input_is_cheaper(
    sign_up: SignUp, api_server: FakeServer, provider: str, model: str, details, cost: float
):
    api = await with_key(sign_up, provider)
    plain = SAYS[provider]("Hi")
    text = plain.read().decode()
    if provider == "openai":
        text = text.replace(
            '"total_tokens"', f'"input_tokens_details": {json.dumps(details)}, "total_tokens"'
        )
    else:
        text = text.replace(
            '"thoughtsTokenCount"', f'"cachedContentTokenCount": {details}, "thoughtsTokenCount"'
        )
    assert text != plain.text
    api_server.script = [
        httpx.Response(200, stream=httpx.ByteStream(text.encode()), headers=plain.headers)
    ]
    _, result = await run(api, config(binding(provider, model=model)))
    assert result["run"]["input_tokens"] == 1_000
    assert result["run"]["cost_usd"] == pytest.approx(cost)


async def test_a_cost_limit_stops_a_listed_model_before_it_is_asked(
    sign_up: SignUp, api_server: FakeServer
):
    api = await with_key(sign_up, "openai")
    limits = {"max_cost_usd": 0.01, "max_output_tokens": 4_096}
    _, result = await run(api, config(binding("openai", model="gpt-6.2-sol"), limits=limits))
    assert result["run"]["error_code"] == "cost_limit" and not api_server.requests


async def test_what_openai_is_asked(sign_up: SignUp, api_server: FakeServer):
    api = await with_key(sign_up, "openai")
    api_server.script = [SAYS["openai"]("Hi")]
    parameters = {"temperature": 0.5, "top_p": 0.9, "reasoning_effort": "low"}
    await run(api, config(binding("openai", parameters=parameters)))
    [asked] = api_server.asked
    assert asked.pop("instructions").startswith("Be kind.")
    assert asked == {
        "model": "a-model",
        "input": [{"role": "user", "content": "Hello"}],
        "max_output_tokens": 4_096,
        "stream": True,
        "store": False,
        "temperature": 0.5,
        "top_p": 0.9,
        "reasoning": {"effort": "low"},
    }


async def test_what_gemini_is_asked(sign_up: SignUp, api_server: FakeServer):
    api = await with_key(sign_up, "google_gemini")
    thought = {"text": "I should look.", "thought": True}
    api_server.script = [generates(thought, {"text": "Hi"})]
    parameters = {"temperature": 0.5, "stop": ["END"], "seed": 3, "reasoning_effort": "xhigh"}
    events, result = await run(api, config(binding("google_gemini", parameters=parameters)))
    assert result["output"] == "Hi"
    deltas = [(e["thinking"], e["text"]) for e in events if e["type"] == "delta"]
    assert deltas == [(True, "I should look."), (False, "Hi")]
    [asked] = api_server.asked
    assert asked["systemInstruction"]["parts"][0]["text"].startswith("Be kind.")
    assert asked["contents"] == [{"role": "user", "parts": [{"text": "Hello"}]}]
    assert asked["store"] is False
    assert asked["generationConfig"] == {
        "maxOutputTokens": 4_096,
        "temperature": 0.5,
        "stopSequences": ["END"],
        "seed": 3,
        "thinkingConfig": {"thinkingLevel": "XHIGH", "includeThoughts": True},
    }


async def test_what_a_compatible_server_is_asked(sign_up: SignUp, api_server: FakeServer):
    api = await with_key(sign_up, "openai_compatible", header="X-Key", scheme="")
    api_server.script = [chats({"reasoning_content": "Hmm."}, {"content": "Hi"})]
    parameters = {"stop": ["END"], "seed": 3, "frequency_penalty": 0.1}
    output = {"format": "json", "json_schema": SCHEMA, "on_invalid": "fail"}
    given = config(binding("openai_compatible", parameters=parameters), output=output)
    events, result = await run(api, given)
    assert result["run"]["error_code"] == "output_invalid"
    assert next(e for e in events if e["type"] == "delta")["thinking"] is True
    [request], [asked] = api_server.requests, api_server.asked
    assert request.headers["x-key"] == SECRET and "authorization" not in request.headers
    assert asked["messages"][0]["role"] == "system"
    assert asked["messages"][1:] == [{"role": "user", "content": "Hello"}]
    assert (asked["max_tokens"], asked["stop"], asked["seed"]) == (4_096, ["END"], 3)
    assert asked["stream_options"] == {"include_usage": True}
    held = asked["response_format"]["json_schema"]
    assert held["strict"] is True and held["schema"]["additionalProperties"] is False


@pytest.mark.parametrize("provider", ["google_gemini", "openai_compatible"])
async def test_a_conversation_that_lost_its_start_still_begins_with_its_user(
    sign_up: SignUp, api_server: FakeServer, provider: str
):
    api = await with_key(sign_up, provider)
    api_server.script = [SAYS[provider]("Hi")]
    harness = await api.create_harness()
    await api.save(harness, config(binding(provider)))
    body = {
        "values": {"user_message": "And?"},
        "history": [{"role": "assistant", "text": "Yes."}],
    }
    done = await api.http.post(f"{api.ws}/harnesses/{harness['id']}/runs", json=body)
    assert '"completed"' in done.text
    turns = api_server.asked[0].get("contents") or api_server.asked[0]["messages"][1:]
    assert len(turns) == 3 and turns[0]["role"] == "user" and "left out" in json.dumps(turns[0])


async def test_a_server_without_a_key_gets_none(sign_up: SignUp, api_server: FakeServer):
    api = await sign_up("Ada")
    api_server.script = [SAYS["self_hosted"]("Hi")]
    _, result = await run(api, config(binding("self_hosted", credential=None)))
    assert result["output"] == "Hi"
    assert "authorization" not in api_server.requests[0].headers


# Tools


async def test_openai_gets_its_own_items_back_with_the_tools_answer(
    sign_up: SignUp, api_server: FakeServer, server: ToolServer
):
    api = await with_key(sign_up, "openai")
    server.answers = [(200, '{"state": "shipped"}', "")]
    asks = function_call({"id": "7"})
    api_server.script = [responds(THOUGHT, asks), SAYS["openai"]('{"answer": "shipped"}')]
    output = {"format": "json", "json_schema": SCHEMA}
    given = config(binding("openai"), tools={"items": [tool(server)]}, output=output)
    _, result = await run(api, given)
    assert result["output"] == '{"answer": "shipped"}'
    first, second = api_server.asked
    assert first["tools"][0]["name"] == "order" and first["tools"][0]["strict"] is False
    # It can use tools and be held to a schema at once.
    assert first["text"]["format"]["strict"] is True
    assert second["input"][0] == first["input"][0]
    assert second["input"][1:3] == [THOUGHT, asks]
    assert second["input"][3]["type"] == "function_call_output"
    assert second["input"][3]["call_id"] == "call_x" and "shipped" in second["input"][3]["output"]


async def test_gemini_gets_its_signature_back(
    sign_up: SignUp, api_server: FakeServer, server: ToolServer
):
    api = await with_key(sign_up, "google_gemini")
    api_server.script = [generates(GEMINI_CALL), generates({"text": "Shipped"})]
    given = config(binding("google_gemini"), tools={"items": [tool(server)]})
    _, result = await run(api, given)
    assert result["output"] == "Shipped"
    first, second = api_server.asked
    assert first["tools"][0]["functionDeclarations"][0]["name"] == "order"
    assert second["contents"][1] == {"role": "model", "parts": [GEMINI_CALL]}
    [answer] = second["contents"][2]["parts"]
    assert answer["functionResponse"]["id"] == "g1"
    assert "ok" in answer["functionResponse"]["response"]["result"]


async def test_a_compatible_servers_tool_call_arrives_in_pieces(
    sign_up: SignUp, api_server: FakeServer, server: ToolServer
):
    api = await with_key(sign_up, "openai_compatible")
    asks = chats({"reasoning_content": "Hmm."}, *chat_call('{"id": "7"}'), finish="tool_calls")
    api_server.script = [asks, SAYS["openai_compatible"]("Shipped")]
    given = config(binding("openai_compatible"), tools={"items": [tool(server)]})
    _, result = await run(api, given)
    assert result["output"] == "Shipped"
    assert server.seen[0]["target"] == "/orders/7"
    asked, answer = api_server.asked[1]["messages"][-2:]
    assert asked["tool_calls"][0] == {
        "id": "call_x",
        "type": "function",
        "function": {"name": "order", "arguments": '{"id": "7"}'},
    }
    assert asked["reasoning_content"] == "Hmm."
    assert answer["role"] == "tool" and answer["tool_call_id"] == "call_x"


@pytest.mark.parametrize("provider", ["openai", "openai_compatible", "google_gemini"])
async def test_the_next_model_is_told_what_a_tool_did_for_the_first(
    sign_up: SignUp, api_server: FakeServer, server: ToolServer, ollama: FakeOllama, provider: str
):
    api = await with_key(sign_up, provider)
    ollama.script = [ollama_asks(("order", {"id": "7"})), httpx.Response(500, json={"error": "x"})]
    api_server.script = [SAYS[provider]("Shipped")]
    local = {"id": "local", "provider": "ollama", "model": "llama3.2"}
    given = config(local, binding(provider), tools={"items": [tool(server)]})
    given["reliability"]["max_attempts"] = 1
    _, result = await run(api, given)
    assert result["output"] == "Shipped", result["run"]["error_message"]
    assert len(server.seen) == 1
    sent = json.dumps(api_server.asked[0])
    assert '"order"' in sent and "ok" in sent
    if provider == "google_gemini":
        assert "skip_thought_signature_validator" in sent


async def test_arguments_that_are_not_json_are_refused(
    sign_up: SignUp, api_server: FakeServer, server: ToolServer
):
    api = await with_key(sign_up, "openai")
    api_server.script = [responds(function_call('{"id": ')), SAYS["openai"]("Sorry")]
    _, result = await run(api, config(binding("openai"), tools={"items": [tool(server)]}))
    assert result["output"] == "Sorry" and not server.seen


# Failures

KEY_REASON = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}


@pytest.mark.parametrize(
    ("provider", "reply", "code", "said"),
    [
        ("openai", lambda: refuses(401, {"code": "invalid_api_key", "message": f"bad {SECRET}"}),
         "key_not_usable", "removed]"),
        ("openai", lambda: refuses(429, {"code": "insufficient_quota", "message": "No credit"}),
         "key_not_usable", "No credit"),
        ("openai", lambda: refuses(429, {"code": "rate_limit_exceeded", "message": "slow down"}),
         "rate_limited", "slow down"),
        ("openai", lambda: refuses(400, {"code": "context_length_exceeded", "message": "long"}),
         "context_overflow", "long"),
        ("openai", lambda: refuses(404, {"code": "model_not_found", "message": "no a-model"}),
         "model_missing", "no a-model"),
        ("openai", lambda: sse({"type": "error", "code": "server_error", "message": "oops"}),
         "provider_unavailable", "oops"),
        ("openai", lambda: sse({"type": "response.failed", "response": {
            "error": {"code": "rate_limit_exceeded", "message": "busy"}}}),
         "rate_limited", "busy"),
        ("openai", lambda: sse({"type": "response.created"}),
         "provider_unavailable", "before the answer was complete"),
        ("openai", lambda: responds(message("No.", "refusal")), "declined", "declined"),
        ("openai", lambda: responds(function_call({"id": "7"}), status="incomplete",
                                    why="max_output_tokens"), "output_limit", "cut off"),
        ("azure", lambda: refuses(404, {"code": "DeploymentNotFound", "message": "none"}),
         "model_missing", "Azure said"),
        ("google_gemini", lambda: refuses(400, {"code": 400, "status": "INVALID_ARGUMENT",
            "message": "API key not valid.", "details": [KEY_REASON]}),
         "key_not_usable", "“key”"),
        ("google_gemini", lambda: refuses(429, {"code": 429, "status": "RESOURCE_EXHAUSTED",
            "message": "quota"}), "rate_limited", "quota"),
        ("google_gemini", lambda: sse({"error": {"code": 503, "status": "UNAVAILABLE",
            "message": "overloaded"}}), "provider_unavailable", "overloaded"),
        ("google_gemini", lambda: sse({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}),
         "declined", "prohibited content"),
        ("google_gemini", lambda: generates({"text": "x"}, reason="SAFETY"), "declined", "safety"),
        ("google_gemini", lambda: generates(reason="MALFORMED_FUNCTION_CALL"),
         "provider_unavailable", "malformed function call"),
        ("google_gemini", lambda: generates(GEMINI_CALL, reason="MAX_TOKENS"),
         "output_limit", "cut off"),
        ("openai_compatible", lambda: refuses(500, "it broke"), "provider_unavailable", "it broke"),
        ("openai_compatible", lambda: httpx.Response(302, headers={"location": "http://10.0.0.1"}),
         "request_refused", "redirect"),
        ("openai_compatible", lambda: httpx.Response(200, stream=httpx.ByteStream(b"data: {\n\n")),
         "provider_unavailable", "cannot be read"),
        ("openai_compatible", lambda: chats({"content": "x"}, finish="content_filter"),
         "declined", "declined"),
        ("openai_compatible", lambda: chats(*chat_call('{"id": "7"}'), finish="length"),
         "output_limit", "cut off"),
        ("openai_compatible", lambda: sse({"choices": [{"delta": {"content": "x"}}]}),
         "provider_unavailable", "before the answer was complete"),
        ("openai_compatible", lambda: httpx.ConnectError("no route"), "network", "gateway"),
        ("openai_compatible", lambda: httpx.ReadTimeout("slow"), "provider_timeout", "too long"),
    ],
)  # fmt: skip
async def test_each_failure_is_named(
    sign_up: SignUp,
    api_server: FakeServer,
    server: ToolServer,
    provider: str,
    reply: Callable,
    code: str,
    said: str,
):
    api = await with_key(sign_up, provider)
    api_server.script = [reply()]
    given = config(binding(provider), tools={"items": [tool(server)]})
    given["reliability"]["max_attempts"] = 1
    events, result = await run(api, given)
    assert result["run"]["error_code"] == code, result["run"]
    assert said in result["run"]["error_message"]
    assert not server.seen and "4f9a8c21" not in json.dumps(events)


# Where a call may go


async def test_an_address_on_a_private_network_is_refused_until_allowed(
    app: FastAPI, sign_up: SignUp, server: ToolServer
):
    api = await sign_up("Ada")
    chunk = {"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}
    server.answers = [(200, f"data: {json.dumps(chunk)}\n\n", "")]
    given = config(binding("self_hosted", credential=None, base_url=f"{server.base}/v1"))
    _, result = await run(api, given)
    assert "TYR_MODEL_PRIVATE_HOSTS" in result["run"]["error_message"] and not server.seen

    wire: Wire = app.state.wire
    before = wire._network
    wire._network = Network([server.base.removeprefix("http://")])
    try:
        _, result = await run(api, given)
    finally:
        wire._network = before
    assert result["output"] == "Hi"
    assert server.seen[0]["target"] == "/v1/chat/completions"


async def test_a_name_that_leads_inside_is_refused(app: FastAPI, sign_up: SignUp):
    async def resolve(host: str, port: int) -> list[str]:
        return ["169.254.169.254"]

    api = await sign_up("Ada")
    wire: Wire = app.state.wire
    before = wire._network
    wire._network = Network([], resolve)
    try:
        given = config(binding("openai_compatible", credential=None))
        _, result = await run(api, given)
    finally:
        wire._network = before
    assert "private network" in result["run"]["error_message"]


async def test_a_key_is_only_sent_to_its_own_server(sign_up: SignUp, api_server: FakeServer):
    api = await with_key(sign_up, "openai")
    harness = await api.create_harness()
    elsewhere = binding("openai_compatible", base_url="https://evil.example.com/v1")
    saved = await api.save(harness, config(elsewhere))
    assert saved.status_code == 200, saved.text
    url = f"{api.ws}/harnesses/{harness['id']}/runs"
    refused = await api.http.post(url, json={"values": {"user_message": "Hello"}})
    assert refused.status_code == 422
    assert "only for https://api.openai.com" in refused.json()["error"]["message"]
    assert not api_server.requests


# Configuration


@pytest.mark.parametrize(
    ("extra", "path", "code"),
    [
        ({"provider": "openai", "parameters": {"seed": 1}},
         "parameters.seed", "parameter_unsupported"),
        ({"provider": "azure", "parameters": {"stop": ["x"]}},
         "parameters.stop", "parameter_unsupported"),
        ({"provider": "google_gemini", "parameters": {"reasoning_effort": "max"}},
         "parameters.reasoning_effort", "effort_unsupported"),
        ({"provider": "openai", "base_url": "https://x.com"}, "base_url", "address_not_used"),
        ({"provider": "azure", "base_url": "acme.com"}, "base_url", "url_invalid"),
        ({"provider": "azure", "base_url": "https://me:pw@acme.com"}, "base_url", "url_invalid"),
        ({"provider": "azure", "base_url": "https://acme.com/v1?key=1"}, "base_url", "url_invalid"),
        ({"provider": "azure", "base_url": "https://[::1"}, "base_url", "url_invalid"),
        ({"provider": "self_hosted", "base_url": "http://x/v1/chat/completions"},
         "base_url", "url_invalid"),
    ],
)  # fmt: skip
def test_settings_a_provider_does_not_take_are_errors(extra: dict, path: str, code: str):
    given = config({"id": "main", "model": "a-model", **extra})
    found = [i for i in validate(HarnessConfig.model_validate(given)) if i.severity == "error"]
    assert [(i.path, i.code) for i in found] == [(f"models.bindings[0].{path}", code)]


def test_what_is_missing_stops_a_run():
    def missing(provider: str) -> set[str]:
        bare = binding(provider, credential=None, base_url=None)
        return {i.code for i in run_blockers(HarnessConfig.model_validate(config(bare)))}

    assert missing("openai") == missing("google_gemini") == {"credential_missing"}
    assert missing("azure") == {"credential_missing", "address_missing"}
    assert missing("openai_compatible") == missing("self_hosted") == {"address_missing"}


def shape(properties: dict, **extra) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), **extra}


def test_a_schema_is_only_handed_over_when_it_keeps_its_meaning():
    text = {"type": "string"}
    full = shape({"a": {"title": "A", "minLength": 2, **text}})
    assert strict(full) == shape({"a": text}, additionalProperties=False)
    assert enforceable(full) == shape({"a": text})
    optional = {**full, "required": []}
    assert strict(optional) is None and enforceable(optional) is not None
    # A property may have the name of a keyword.
    assert strict(shape({"title": text, "allOf": text})) is not None
    for lost in (
        shape({"a": {"allOf": [text]}}),
        shape({"a": {"type": "object"}}),
        shape({"a": {"$ref": "https://example.com/x"}}),
        {"type": "array", "items": text},
    ):
        assert strict(lost) is None and enforceable(lost) is None
    assert enforceable(shape({"a": {"const": "x"}})) == shape({"a": {"enum": ["x"]}})
