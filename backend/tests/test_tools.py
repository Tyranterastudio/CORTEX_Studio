"""Tools called over real HTTP, on a server of the test's own. The model is a scripted stand-in."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_runs import SCHEMA, FakeOllama, config, ndjson, ollama, run, says
from tyrantera.core.queue import LeaseLost
from tyrantera.harness.domain.config import HarnessConfig, HttpHandler
from tyrantera.harness.domain.validation import validate
from tyrantera.harness.runtime import runner as runner_module
from tyrantera.harness.runtime.http_tool import HttpTools, ToolError
from tyrantera.harness.runtime.network import Network, is_public
from tyrantera.harness.runtime.provider import ToolCall
from tyrantera.harness.runtime.toolbox import Checked

__all__ = ["ollama"]


@dataclass
class ToolServer:
    base: str = ""
    # (status, body, extra header lines), used in order. The last one repeats.
    answers: list[tuple[int, str, str]] = field(default_factory=lambda: [(200, '{"ok": true}', "")])
    seen: list[dict] = field(default_factory=list)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        line, *headers = head.strip().split("\r\n")
        fields = {k.lower(): v for k, v in (h.split(": ", 1) for h in headers)}
        body = await reader.readexactly(int(fields.get("content-length", 0)))
        method, target, _ = line.split(" ")
        self.seen.append(
            {"method": method, "target": target, "headers": fields, "body": body.decode()}
        )
        status, text, extra = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if status == 0:
            await asyncio.sleep(30)
        data = text.encode()
        writer.write(f"HTTP/1.1 {status} X\r\nContent-Length: {len(data)}\r\n{extra}\r\n".encode())
        writer.write(data)
        await writer.drain()
        writer.close()


@pytest.fixture
async def server(app: FastAPI) -> AsyncIterator[ToolServer]:
    tool_server = ToolServer()
    listener = await asyncio.start_server(tool_server.handle, "127.0.0.1", 0)
    port = listener.sockets[0].getsockname()[1]
    tool_server.base = f"http://127.0.0.1:{port}"
    before = app.state.runner.tools
    networks = app.state.networks
    network = Network([f"127.0.0.1:{port}"])
    app.state.runner.tools, app.state.networks = HttpTools(network), [network]
    yield tool_server
    app.state.runner.tools, app.state.networks = before, networks
    listener.close()


ORDER = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}


def tool(server: ToolServer, path: str = "/orders/{id}", **extra) -> dict:
    handler = {"url": server.base + path, "method": extra.pop("method", "GET")}
    base = {"name": "order", "description": "Look up", "input_schema": ORDER, "handler": handler}
    return {**base, **extra}


def asks(*calls: tuple[str, object]) -> httpx.Response:
    parts = [{"function": {"name": n, "arguments": a}} for n, a in calls]
    return ndjson(
        {"message": {"role": "assistant", "content": "Let me look.", "tool_calls": parts}},
        {"message": {"content": ""}, "done": True, "done_reason": "stop"},
    )


def with_tools(*tools: dict, **modules) -> dict:
    return config(tools={"items": list(tools)}, **modules)


def tool_steps(result: dict) -> list[dict]:
    return [s for s in result["run"]["steps"] if s["type"] == "tool"]


async def test_a_tool_is_called_and_its_answer_reaches_the_model(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ollama.script = [asks(("order", {"id": "a/../b?c", "page": 2})), says("It shipped")]
    events, result = await run(await sign_up("Ada"), with_tools(tool(server)))
    assert result["output"] == "It shipped"
    [seen] = server.seen
    assert (seen["method"], seen["target"]) == ("GET", "/orders/a%2F..%2Fb%3Fc?page=2")
    assert seen["headers"]["idempotency-key"]

    first, second = ollama.asked
    assert first["tools"][0]["function"]["name"] == "order"
    assistant, answer = second["messages"][-2:]
    assert assistant["tool_calls"][0]["function"]["arguments"]["page"] == 2
    assert answer == {"role": "tool", "tool_name": "order", "content": '{"ok": true}'}

    assert events[0]["type"] == "started" and events[0]["run_id"] == result["run"]["id"]
    assert [s["status"] for s in tool_steps(result)] == ["done"]
    # Shown while running, and not stored.
    assert any(e["type"] == "tool_result" for e in events)
    assert "a/../b" not in json.dumps(result["run"])


async def test_what_the_model_asks_for_is_checked_first(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ollama.script = [
        asks(("delete_everything", {}), ("order", {"id": 5}), ("order", "nonsense")),
        says("Sorry"),
    ]
    _, result = await run(await sign_up("Ada"), with_tools(tool(server)))
    assert not server.seen
    assert [s["status"] for s in tool_steps(result)] == ["refused"] * 3
    told = [m["content"] for m in ollama.asked[1]["messages"] if m["role"] == "tool"]
    assert "The tools are: order." in told[0]
    assert '$.id: does not meet type "string"' in told[1]


async def test_a_body_is_sent_and_failures_are_retried(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    server.answers = [(503, "", ""), (200, "saved", "")]
    ollama.script = [asks(("order", {"id": "7"})), says("Done")]
    cfg = with_tools(
        tool(server, "/save", method="POST", effect="write", idempotent=True, max_attempts=2)
    )
    _, result = await run(await sign_up("Ada"), cfg)
    assert [json.loads(s["body"]) for s in server.seen] == [{"id": "7"}] * 2
    assert len({s["headers"]["idempotency-key"] for s in server.seen}) == 1
    assert tool_steps(result)[0]["attempts"] == 2


@pytest.mark.parametrize("effect", ["read", "write"])
async def test_a_call_that_can_change_something_is_told_before_it_is_made(
    app: FastAPI, server: ToolServer, effect: str
):
    server.answers = [(503, "", ""), (200, "saved", "")]
    seen_when_told: list[int] = []

    async def acting() -> None:
        seen_when_told.append(len(server.seen))

    async def refusing() -> None:
        raise LeaseLost

    item = tool(server, "/save", method="POST", effect=effect, idempotent=True, max_attempts=2)
    cfg = HarnessConfig.model_validate(with_tools(item))
    box = app.state.runner.toolbox(uuid.uuid4(), cfg, acting)
    checked = await box.check(ToolCall("order", {"id": "7"}))
    assert isinstance(checked, Checked)
    answer = await box.use(checked, uuid.uuid4(), approved=None)
    assert (answer.event.status, len(server.seen)) == ("done", 2)
    assert seen_when_told == ([0] if effect == "write" else [])

    if effect == "write":
        box = app.state.runner.toolbox(uuid.uuid4(), cfg, refusing)
        with pytest.raises(LeaseLost):
            await box.use(checked, uuid.uuid4(), approved=None)
        assert len(server.seen) == 2


@pytest.mark.parametrize(
    ("answer", "extra", "detail"),
    [
        ((302, "", "Location: http://169.254.169.254/\r\n"), {}, "redirect"),
        ((404, "secret page", ""), {}, "status 404"),
        ((200, "x" * 64_001, ""), {}, "over 64,000 bytes"),
        ((200, "x", "Content-Encoding: gzip\r\n"), {}, "packed"),
        ((0, "", ""), {"timeout_seconds": 0.1}, "within 0.1 seconds"),
        ((200, '{"ok": 1}', ""), {"output_schema": SCHEMA}, "does not match its schema"),
    ],
)
async def test_a_failing_tool_is_reported_to_the_model(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, answer, extra: dict, detail: str
):
    server.answers = [answer]
    ollama.script = [asks(("order", {"id": "1"})), says("It failed")]
    _, result = await run(await sign_up("Ada"), with_tools(tool(server, **extra)))
    assert result["output"] == "It failed"
    [step] = tool_steps(result)
    assert step["status"] == "failed" and detail in step["detail"]
    assert "secret page" not in json.dumps(ollama.asked)


async def approving(
    ada: Api, app: FastAPI, cfg: dict, decide: Callable[[str], Awaitable[None]]
) -> dict:
    harness = await ada.create_harness(config=cfg)
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    running = asyncio.create_task(ada.http.post(url, json={"values": {"user_message": "Hi"}}))
    waiting = app.state.runner._waiting
    async with asyncio.timeout(10):
        while not waiting:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    [(call_id, wait)] = waiting.items()
    await decide(f"/runs/{wait.run_id}/approvals/{call_id}")
    return json.loads((await running).text.splitlines()[-1])


@pytest.mark.parametrize("approved", [True, False])
async def test_a_person_decides(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, app: FastAPI, approved: bool
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    added = await ada.http.post(
        f"{ada.ws}/members", json={"email": "eve@example.com", "role": "owner"}
    )
    assert added.is_success
    ollama.script = [asks(("order", {"id": "1"})), says("OK")]

    async def decide(path: str) -> None:
        await asyncio.sleep(0.6)  # Longer than the run may take, which waiting does not count to.
        body = {"approved": approved}
        assert not server.seen
        # Not even another owner, who has not been shown the call.
        assert (await eve.http.post(ada.ws + path, json=body)).status_code == 404
        assert (await ada.http.post(ada.ws + path, json=body)).status_code == 204
        assert (await ada.http.post(ada.ws + path, json=body)).status_code == 404

    cfg = with_tools(
        tool(server, effect="consequential", approval="always"),
        limits={"max_wall_clock_seconds": 0.5},
    )
    result = await approving(ada, app, cfg, decide)
    assert result["output"] == "OK"
    assert len(server.seen) == approved
    [step] = tool_steps(result)
    assert (step["status"], step["approved"]) == ("done" if approved else "declined", approved)


async def test_no_answer_counts_as_no(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(runner_module, "APPROVAL_SECONDS", 0.05)
    ollama.script = [asks(("order", {"id": "1"})), says("OK")]
    _, result = await run(await sign_up("Ada"), with_tools(tool(server, approval="always")))
    assert not server.seen
    assert tool_steps(result)[0]["status"] == "declined"


async def test_the_tool_limit_stops_a_loop(sign_up: SignUp, ollama: FakeOllama, server: ToolServer):
    ollama.script = [asks(("order", {"id": "1"})) for _ in range(5)]
    cfg = with_tools(tool(server), limits={"max_tool_calls": 2})
    _, result = await run(await sign_up("Ada"), cfg)
    assert result["run"]["error_code"] == "tool_limit"
    assert len(server.seen) == 2


async def test_json_output_with_tools(sign_up: SignUp, ollama: FakeOllama, server: ToolServer):
    ollama.script = [asks(("order", {"id": "1"})), says("Shipped"), says('{"answer": "Shipped"}')]
    output = {
        "format": "json",
        "json_schema": SCHEMA,
        "on_invalid": "retry_with_feedback",
        "max_repair_attempts": 1,
    }
    _, result = await run(await sign_up("Ada"), with_tools(tool(server), output=output))
    assert result["output"] == '{"answer": "Shipped"}'
    first, _, last = ollama.asked
    assert "format" not in first and "matches this schema" in first["messages"][0]["content"]
    assert last["format"] == SCHEMA and "tools" not in last
    # The tool's answer is still there when the response is repaired.
    assert [m["role"] for m in last["messages"]][-4:] == ["assistant", "tool", "assistant", "user"]


async def test_a_fallback_model_knows_what_was_done(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ollama.script = [asks(("order", {"id": "1"})), ndjson({"error": "x"}, status=400), says("Done")]
    cfg = {
        **config(("a", "b"), "ordered_fallback"),
        "tools": {"items": [tool(server)]},
    }
    _, result = await run(await sign_up("Ada"), cfg)
    assert (result["output"], result["run"]["model"]) == ("Done", "b")
    assert ollama.asked[2]["messages"][-1]["role"] == "tool"
    assert len(server.seen) == 1


@pytest.mark.parametrize("then", ["redact", "block"])
async def test_policies_cover_arguments_and_answers(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, then: str
):
    server.answers = [(200, '{"mail": "b\\u0040example.com"}', "")]
    ollama.script = [asks(("order", {"id": "a@example.com"})), says("Done")]
    policy = {"id": "p", "kind": "personal_information", "stage": "tool", "enforcement": then}
    cfg = with_tools(tool(server, "/find"), guardrails={"policies": [policy]})
    events, result = await run(await sign_up("Ada"), cfg)
    assert "example.com" not in json.dumps(events)
    if then == "block":
        assert not server.seen
        assert result["run"]["error_code"] == "policy_blocked"
    else:
        assert "%5Bemail" in server.seen[0]["target"]
        assert "[email address removed]" in ollama.asked[1]["messages"][-1]["content"]


async def test_one_tool_can_be_tested(sign_up: SignUp, server: ToolServer, app: FastAPI):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness = await ada.create_harness(config=with_tools(tool(server, approval="always")))
    url = f"{ada.ws}/harnesses/{harness['id']}/tools"
    good = (await ada.http.post(f"{url}/order/test", json={"arguments": {"id": "1"}})).json()
    assert (good["event"]["status"], good["text"]) == ("done", '{"ok": true}')
    bad = (await ada.http.post(f"{url}/order/test", json={"arguments": {}})).json()
    assert bad["event"]["status"] == "refused"
    assert len(server.seen) == 1
    assert (await ada.http.post(f"{url}/nope/test", json={})).status_code == 404
    assert (await eve.http.post(f"{url}/order/test", json={})).status_code == 404
    log = (await ada.http.get(f"{ada.ws}/audit-events")).text
    assert "tool.tested" in log


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "169.254.169.254",
        "0.0.0.0",  # noqa: S104
        "::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",
        "2002:a00:1::",
        "fe80::1%eth0",
        "fd00::1",
        "224.0.0.1",
        "100.64.0.1",
    ],
)
async def test_private_addresses_are_refused(address: str):
    assert not is_public(address)

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34", address]

    tools = HttpTools(Network([], resolve))
    with pytest.raises(ToolError, match="private network"):
        await tools.call(HttpHandler(url="https://innocent.example/x"), {}, call_id="1")


def test_public_addresses_are_allowed():
    assert is_public("93.184.216.34") and is_public("2606:2800:220:1::1")


async def test_the_connection_goes_to_the_address_that_was_checked(server: ToolServer):
    port = server.base.rpartition(":")[2]
    asked = 0

    async def resolve(host: str, port: int) -> list[str]:
        nonlocal asked
        asked += 1
        return ["127.0.0.1"]

    tools = HttpTools(Network([f"tool.example:{port}"], resolve))
    handler = HttpHandler(url=f"http://tool.example:{port}/x")
    assert await tools.call(handler, {}, call_id="1") == '{"ok": true}'
    assert asked == 1
    assert server.seen[0]["headers"]["host"] == f"tool.example:{port}"


@pytest.mark.parametrize("name", ["..", ".", ""])
async def test_an_argument_cannot_climb_out_of_its_place(name: str, server: ToolServer):
    tools = HttpTools(Network([server.base.removeprefix("http://")]))
    with pytest.raises(ToolError, match="cannot be used"):
        await tools.call(HttpHandler(url=server.base + "/a/{id}"), {"id": name}, call_id="1")


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://example.com/x", "full address"),
        ("example.com/x", "full address"),
        ("https://{id}.example.com/", "plain name"),
        ("https://me:pw@example.com/", "password"),
        ("https://example.com/?q={id}", "Only the path"),
        ("https://example.com/{other}", "required input"),
        ("https://example.com:99999/", "not a web address"),
        ("https://[::1/", "not a web address"),
    ],
)
def test_addresses_are_validated(url: str, message: str):
    item = {"name": "t", "description": "d", "input_schema": ORDER, "handler": {"url": url}}
    found = validate(HarnessConfig.model_validate({"tools": {"items": [item]}}))
    assert any(i.path == "tools.items[0].handler.url" and message in i.message for i in found)
