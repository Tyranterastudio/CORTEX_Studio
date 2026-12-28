"""Input that is meant to stall, crash, leak or slip past something."""

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import PASSWORD, SignUp
from tests.test_guardrails import policy
from tests.test_runs import SCHEMA, FakeOllama, config, ollama, run, says
from tests.test_tools import ToolServer, asks, server, tool, with_tools
from tyrantera.app import create_app
from tyrantera.core.config import Settings
from tyrantera.core.logging import JsonFormatter
from tyrantera.harness.domain import validation
from tyrantera.harness.domain.config import HarnessConfig, HttpHandler
from tyrantera.harness.domain.validation import validate
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.runtime.anthropic import make_client
from tyrantera.harness.runtime.http_tool import HttpTools, ToolError
from tyrantera.harness.runtime.network import AddressNotFound, Network, is_public
from tyrantera.harness.runtime.output import check_value
from tyrantera.harness.runtime.wire import Call, ProviderError, Wire

__all__ = ["ollama", "server"]

DRAFT = "https://json-schema.org/draft/2020-12/schema"


# Signing in


async def test_guesses_sent_together_are_all_counted(client: AsyncClient, sign_up: SignUp):
    await sign_up("ada")

    async def guess(password: str) -> int:
        body = {"email": "ada@example.com", "password": password}
        return (await client.post("/v1/auth/login", json=body)).status_code

    statuses = await asyncio.gather(*(guess(f"wrong {n}") for n in range(12)))
    assert sorted(statuses) == [401] * 3 + [429] * 9
    assert await guess(PASSWORD) == 429


async def test_signing_in_clears_earlier_mistakes(client: AsyncClient, sign_up: SignUp):
    await sign_up("ada")
    for password in ("wrong", "wrong", PASSWORD) * 2:
        response = await client.post(
            "/v1/auth/login", json={"email": "ada@example.com", "password": password}
        )
        assert response.status_code == (200 if password == PASSWORD else 401)


# Schemas and nesting


def json_output(schema: dict) -> dict:
    return {"output": {"format": "json", "json_schema": schema}}


def test_a_long_list_of_different_items_is_checked_quickly():
    items = [{"a": n} for n in range(20_000)]
    started = time.monotonic()
    assert check_value(items, {"uniqueItems": True}) == []
    assert "uniqueItems" in check_value([*items, {"a": 1.0}], {"uniqueItems": True})[0]
    # The same in the schema itself, which the server checks on every save.
    config = HarnessConfig.model_validate(json_output({"type": items}))
    assert "schema_invalid" in {i.code for i in validate(config)}
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    ("value", "same"),
    [
        ([1, 1.0], True),
        ([1, True], False),
        ([0, False], False),
        ([[1], [True]], False),
        ([{"a": 1, "b": 2}, {"b": 2, "a": 1}], True),
        ([[], {}], False),
        (["1", 1, None], False),
    ],
)
def test_what_counts_as_the_same_item(value: list, same: bool):
    assert bool(check_value(value, {"uniqueItems": True})) == same


@pytest.mark.parametrize(
    ("value", "schema"),
    [
        # A nested `$schema` used to bring back the library's own validator, without the limit.
        (
            {},
            {
                "$ref": "#/$defs/d0",
                "$defs": {
                    **{
                        f"d{n}": {"$schema": DRAFT, "allOf": [{"$ref": f"#/$defs/d{n + 1}"}] * 2}
                        for n in range(40)
                    },
                    "d40": {},
                },
            },
        ),
        # Many choices for many items, without any reference.
        (
            list(range(20_000)),
            {"items": {"anyOf": [*({"const": -n} for n in range(1, 1_000)), {}]}},
        ),
    ],
)
def test_no_schema_escapes_the_time_limit(value: object, schema: dict):
    started = time.monotonic()
    assert check_value(value, schema)[0].startswith("The schema takes too long")
    assert time.monotonic() - started < 10


async def test_a_deeply_nested_schema_locks_nobody_out(sign_up: SignUp):
    ada = await sign_up()
    saved = []
    for depth in (70, 79, 80, 90, 100, 110, 200, 245, 255, 5_000):
        # As text, because the client could not write it either.
        schema = '{"not":' * depth + "{}" + "}" * depth
        body = f'{{"name":"Deep","config":{{"output":{{"format":"json","json_schema":{schema}}}}}}}'
        response = await ada.http.post(
            f"{ada.ws}/harnesses", content=body, headers={"Content-Type": "application/json"}
        )
        assert response.status_code in (201, 400, 422), depth
        if response.status_code == 201:
            assert (await ada.http.get(f"{ada.ws}/harnesses")).status_code == 200
            opened = await ada.http.get(f"{ada.ws}/harnesses/{response.json()['id']}")
            assert opened.status_code == 200
            saved.append(depth)
    # The same on every platform.
    assert saved == [70, 79]


def test_a_schema_too_deep_to_check_is_reported(monkeypatch: pytest.MonkeyPatch):
    # How deep that is depends on the platform, so the check is made to run out here.
    def runs_out(_: object) -> None:
        raise RecursionError

    monkeypatch.setattr(validation, "schema_error", runs_out)
    output = {"format": "json", "json_schema": {"title": "Only in this test, too deep"}}
    issues = validate(HarnessConfig.model_validate({"output": output}))
    assert "schema_too_deep" in [i.code for i in issues]


async def test_a_deeply_nested_expectation_is_refused(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    value = "[" * 250 + "]" * 250
    case = f'{{"name":"Deep","checks":[{{"kind":"field_equals","path":"a","value":{value}}}]}}'
    response = await ada.http.post(
        f"{ada.ws}/harnesses/{harness['id']}/cases",
        content=f'{{"cases":[{case}]}}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


# Text that cannot be stored or sent


def raw(*lines: str) -> httpx.Response:
    """Lines as the model server writes them, with its own escapes."""
    done = '{"message": {"content": ""}, "done": true}'
    return httpx.Response(200, text="\n".join([*lines, done]) + "\n")


def content(text: str) -> str:
    return json.dumps({"message": {"content": text}})


HALF = "\ud800"
REDACTS = {"policies": [policy("personal_information", then="redact")]}


@pytest.mark.parametrize(
    ("reply", "modules", "output"),
    [
        (raw(content(f"a{HALF}")), {"observability": {"capture_content": True}}, "a\ufffd"),
        (raw(json.dumps({"error": f"bo{HALF}\0om"})), {}, None),
        (raw(content(json.dumps({f"b{HALF}\0": 1}))), json_output(SCHEMA), None),
        (
            raw(content(json.dumps({"answer": f"{HALF} a@b.com"}))),
            {**json_output(SCHEMA), "guardrails": REDACTS},
            '{"answer": "\ufffd [email address removed]"}',
        ),
    ],
)
async def test_a_model_cannot_break_a_run_with_odd_text(
    sign_up: SignUp, ollama: FakeOllama, reply: httpx.Response, modules: dict, output: str | None
):
    ollama.script = [reply]
    harness = await (ada := await sign_up()).create_harness(
        config={**config(**modules), "reliability": {"max_attempts": 1}}
    )
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    response = await ada.http.post(url, json={"values": {"user_message": "Hi"}})
    result = json.loads(response.text.splitlines()[-1])
    assert (result["type"], result["output"]) == ("result", output)
    # A run that is missing from the history is one that nobody can look into.
    assert result["recorded"] is True
    assert len((await ada.http.get(url)).json()["items"]) == 1


async def test_a_tool_call_with_odd_text_is_recorded(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    server.answers = [(200, json.dumps({"who": f"a@b.com {HALF}"}), "")]
    ollama.script = [asks(("order", {"id": f"a{HALF}", "b\0": 1})), says("Done")]
    guard = {"policies": [policy("personal_information", "tool", then="redact")]}
    _, result = await run(await sign_up(), with_tools(tool(server), guardrails=guard))
    assert (result["output"], result["recorded"]) == ("Done", True)
    assert server.seen[0]["target"].startswith("/orders/a%EF%BF%BD")


# Where calls may go


@pytest.mark.parametrize("address", ["::127.0.0.1", "::ffff:0:10.0.0.1", "fec0::1", "4000::1"])
def test_only_addresses_in_public_use_are_public(address: str):
    assert not is_public(address)


@pytest.mark.parametrize("host", ["a..example", "a" * 64 + ".example"])
async def test_a_name_no_server_can_have_is_not_found(host: str):
    with pytest.raises(AddressNotFound):
        await Network([]).address(host, 443)


async def test_a_host_name_that_cannot_be_read_is_refused(sign_up: SignUp):
    with pytest.raises(ToolError, match="not a web address"):
        await HttpTools(Network([])).call(HttpHandler(url="https://xn--/x"), {}, call_id="1")
    with pytest.raises(ProviderError, match="not a web address"):
        await anext(Wire(Network([])).events(Call("It", "https://xn--/v1", {})))
    ada = await sign_up()
    body = {"name": "orders", "origin": "https://xn--", "secret": "12345678"}
    assert (await ada.http.post(f"{ada.ws}/credentials", json=body)).status_code == 422


@pytest.mark.parametrize(
    ("path", "arguments", "why"),
    [
        ("/orders?tenant=1", {"tenant": "2"}, "“tenant” is set by the tool's address"),
        ("/orders/{a}{b}/all", {"a": ".", "b": "."}, "cannot be used in the address"),
    ],
)
async def test_an_input_cannot_change_the_rest_of_the_address(
    server: ToolServer, path: str, arguments: dict, why: str
):
    port = server.base.rpartition(":")[2]
    tools = HttpTools(Network([f"127.0.0.1:{port}"]))
    handler = HttpHandler(url=server.base + path)
    with pytest.raises(ToolError, match=why):
        await tools.call(handler, arguments, call_id="1")
    assert not server.seen


async def test_a_fixed_query_is_kept(server: ToolServer):
    port = server.base.rpartition(":")[2]
    tools = HttpTools(Network([f"127.0.0.1:{port}"]))
    handler = HttpHandler(url=f"{server.base}/a/../orders?tenant=1")
    await tools.call(handler, {"page": 2}, call_id="1")
    assert server.seen[0]["target"] == "/orders?tenant=1&page=2"


async def test_a_claude_key_does_not_follow_a_redirect():
    asked = []

    def moved(request: httpx2.Request) -> httpx2.Response:
        asked.append(request.url.host)
        return httpx2.Response(307, headers={"Location": "https://elsewhere.example/"})

    async with make_client() as client:
        client._transport = httpx2.MockTransport(moved)
        client._mounts = {}
        answer = await client.post("https://api.anthropic.com/v1/messages", json={})
    assert (answer.status_code, asked) == (307, ["api.anthropic.com"])


# What gets into the log, and what a crash looks like


async def test_the_log_holds_no_values(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer, caplog
):
    caplog.set_level("INFO")
    ollama.script = [asks(("order", {"id": "s3cret-id"})), says("Done")]
    await run(await sign_up("Ada"), with_tools(tool(server)))
    assert "s3cret-id" in server.seen[0]["target"]
    # A statement that fails, because there is no such harness.
    row = HarnessRun(
        workspace_id=uuid.uuid4(), harness_id=uuid.uuid4(), revision=1, status="completed",
        model_calls=1, duration_ms=1, cut_off=False, steps=[], started_at=datetime.now(UTC),
        content={"messages": [], "output": "s3cret answer"},
    )  # fmt: skip
    assert await app.state.runner._record(row, 30) is False
    logged = "".join(map(JsonFormatter().format, caplog.records))
    assert "INSERT INTO harness_runs" in logged and "The above exception" in logged
    assert "s3cret" not in logged


async def test_a_crash_is_answered_with_the_same_headers(
    app: FastAPI, sign_up: SignUp, monkeypatch: pytest.MonkeyPatch
):
    ada = await sign_up()

    def fails(*_: object, **__: object) -> None:
        raise RuntimeError("s3cret detail")

    monkeypatch.setattr("tyrantera.harness.api.validate", fails)
    transport = ASGITransport(app, raise_app_exceptions=False)
    async with AsyncClient(
        transport=transport, base_url="http://test", cookies=ada.http.cookies
    ) as http:
        response = await http.post("/v1/harness-config/validate", json={})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "s3cret" not in response.text
    for name in ("X-Request-Id", "X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
        assert name in response.headers


# The page


async def test_only_the_built_page_is_served(tmp_path: Path):
    site = tmp_path / "site"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text("the page")
    (site / "assets" / "app.js").write_text("the script")
    (tmp_path / "private.txt").write_text("hunter2")
    app = create_app(Settings(_env_file=None, environment="test", static_dir=site))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        assert (await http.get("/assets/app.js")).text == "the script"
        page = await http.get("/harnesses/1")
        assert page.text == "the page"
        assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
        assert "script-src" not in page.headers["Content-Security-Policy"]
        for path in ("/assets/../../private.txt", "/assets/%2e%2e/%2e%2e/private.txt",
                     "/assets/..%2f..%2fprivate.txt", "/%2e%2e/private.txt"):  # fmt: skip
            assert "hunter2" not in (await http.get(path)).text
        assert (await http.get("/v1/nothing")).json()["error"]["code"] == "not_found"
