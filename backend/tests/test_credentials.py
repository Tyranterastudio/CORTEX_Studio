"""Stored API keys: encrypted, tied to one server, and never shown to a person or a model."""

import asyncio
import json
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import text

from tests.conftest import Api, SignUp
from tests.test_runs import FakeOllama, ollama, run, says
from tests.test_tools import ToolServer, asks, server, tool, tool_steps, with_tools
from tyrantera.core.config import Settings
from tyrantera.core.vault import CannotOpen, LocalVault, decode_key, new_key
from tyrantera.harness.rekey import rekey

__all__ = ["ollama", "server"]

SECRET = 'sk-live-"zq7w\\8c21'


async def store(api: Api, origin: str, **extra):
    body = {"name": "orders", "origin": origin, "secret": SECRET, **extra}
    return await api.http.post(f"{api.ws}/credentials", json=body)


def keyed(server: ToolServer, **extra) -> dict:
    item = tool(server, **extra)
    item["handler"]["credential"] = "orders"
    return item


async def everything_stored(app: FastAPI) -> str:
    async with app.state.sessionmaker() as session:
        tables = await session.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        rows = [
            str(row)
            for table in list(tables)
            for row in await session.scalars(text(f'SELECT t::text FROM "{table}" t'))  # noqa: S608
        ]
    return "\n".join(rows)


async def test_a_tool_sends_the_key_and_nobody_sees_it(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer, caplog
):
    caplog.set_level("DEBUG")
    api = await sign_up("Ada")
    response = await store(api, server.base)
    assert response.status_code == 201, response.text

    # A server that repeats the request, as many debugging endpoints do.
    server.answers = [(200, json.dumps({"you_sent": f"Bearer {SECRET}"}), "")]
    ollama.script = [asks(("order", {"id": "7"})), says("Done")]
    cfg = with_tools(keyed(server), observability={"capture_content": True})
    events, result = await run(api, cfg)

    assert result["output"] == "Done"
    assert server.seen[0]["headers"]["authorization"] == f"Bearer {SECRET}"
    assert "[API key removed]" in ollama.asked[1]["messages"][-1]["content"]

    listed = await api.http.get(f"{api.ws}/credentials")
    assert listed.json()["items"][0]["used_by"] == ["Support"]
    audit = await api.http.get(f"{api.ws}/audit-events")
    assert "credential.added" in audit.text
    seen = [
        response.text, listed.text, audit.text, json.dumps(events), json.dumps(ollama.asked),
        caplog.text, await everything_stored(app),
    ]  # fmt: skip
    for place in seen:
        assert "zq7w" not in place


async def test_a_custom_header_and_replacing_a_key(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    api = await sign_up("Ada")
    await store(api, server.base, header="X-Api-Key", scheme="")
    changed = await api.http.put(
        f"{api.ws}/credentials/orders/secret", json={"secret": "another-key"}
    )
    assert changed.status_code == 204
    harness = await api.create_harness(config=with_tools(keyed(server)))
    tested = await api.http.post(
        f"{api.ws}/harnesses/{harness['id']}/tools/order/test", json={"arguments": {"id": "7"}}
    )
    assert tested.json()["event"]["status"] == "done", tested.text
    assert server.seen[0]["headers"]["x-api-key"] == "another-key"


async def test_a_key_only_goes_to_its_own_server(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    api = await sign_up("Ada")
    await store(api, "https://api.example.com")
    harness = await api.create_harness(config=with_tools(keyed(server)))
    path = f"{api.ws}/harnesses/{harness['id']}"
    ollama.script = [says("Hi")]
    for response in (
        await api.http.post(f"{path}/runs", json={"values": {"user_message": "Hi"}}),
        await api.http.post(f"{path}/tools/order/test", json={"arguments": {"id": "7"}}),
        await api.http.post(f"{path}/evaluations", json={}),
    ):
        assert response.status_code == 422, response.text
        assert "only for https://api.example.com" in response.json()["error"]["message"]
    assert not server.seen and not ollama.asked


async def test_a_key_removed_during_a_run_is_not_sent(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    api = await sign_up("Ada")
    await store(api, server.base)
    config = with_tools(keyed(server))
    await api.create_harness(config=config)
    vault = app.state.runner._vault
    # The same as removing the server's key: the stored one can no longer be read.
    app.state.runner._vault = LocalVault([decode_key(new_key())])
    try:
        ollama.script = [asks(("order", {"id": "7"})), says("Sorry")]
        _, result = await run(api, config)
    finally:
        app.state.runner._vault = vault
    [step] = tool_steps(result)
    assert step["status"] == "failed" and "cannot be read" in step["detail"]
    assert not server.seen


async def test_a_key_moved_to_another_row_does_not_open(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    api = await sign_up("Ada")
    await store(api, "https://api.example.com")
    async with app.state.sessionmaker() as session:
        await session.execute(text("UPDATE credentials SET origin = :o"), {"o": server.base})
        await session.commit()
    ollama.script = [asks(("order", {"id": "7"})), says("Sorry")]
    _, result = await run(api, with_tools(keyed(server)))
    assert "cannot be read" in tool_steps(result)[0]["detail"]
    assert not server.seen


async def test_another_workspace_cannot_use_or_see_a_key(sign_up: SignUp, server: ToolServer):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await store(ada, server.base)
    assert (await eve.http.get(f"{ada.ws}/credentials")).status_code == 404
    assert (await eve.http.get(f"{eve.ws}/credentials")).json()["items"] == []
    assert (await eve.http.delete(f"{eve.ws}/credentials/orders")).status_code == 404
    harness = await eve.create_harness(config=with_tools(keyed(server)))
    response = await eve.http.post(
        f"{eve.ws}/harnesses/{harness['id']}/tools/order/test", json={"arguments": {"id": "7"}}
    )
    assert "does not have" in response.json()["error"]["message"]


async def test_only_owners_and_admins_change_keys(sign_up: SignUp):
    ada, dev = await sign_up("Ada"), await sign_up("Dev")
    await store(ada, "https://api.example.com")
    await ada.http.post(f"{ada.ws}/members", json={"email": "dev@example.com", "role": "developer"})
    path = f"{ada.ws}/credentials"
    assert (await dev.http.get(path)).status_code == 200
    assert (await dev.http.post(path, json={})).status_code == 403
    assert (await dev.http.put(f"{path}/orders/secret", json={})).status_code == 403
    assert (await dev.http.delete(f"{path}/orders")).status_code == 403
    assert (await ada.http.delete(f"{path}/orders")).status_code == 204


@pytest.mark.parametrize(
    "extra",
    [
        {"origin": "http://api.example.com"},
        {"origin": "https://api.example.com/v1"},
        {"origin": "https://me:pw@api.example.com"},
        {"origin": "api.example.com"},
        {"header": "Host"},
        {"header": "X-Key\r\nEvil"},
        {"secret": "short"},
        {"secret": "line\r\nX-Evil: yes"},
        {"name": "Not a name"},
    ],
)
async def test_what_cannot_be_stored(sign_up: SignUp, extra: dict):
    api = await sign_up("Ada")
    body = {"name": "orders", "origin": "https://api.example.com", "secret": SECRET, **extra}
    response = await api.http.post(f"{api.ws}/credentials", json=body)
    assert response.status_code == 422
    assert str(body["secret"]) not in response.text


async def test_a_name_is_used_once(sign_up: SignUp):
    api = await sign_up("Ada")
    first = await store(api, "HTTPS://API.example.com:443/")
    assert first.json()["origin"] == "https://api.example.com"
    assert (await store(api, "https://b.example.com")).status_code == 409


async def test_without_a_server_key_nothing_is_stored(app: FastAPI, sign_up: SignUp):
    api = await sign_up("Ada")
    vault, app.state.vault = app.state.vault, None
    try:
        response = await store(api, "https://api.example.com")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "no_secret_key"
        assert (await api.http.get(f"{api.ws}/credentials")).json()["can_store"] is False
    finally:
        app.state.vault = vault


async def test_the_server_key_can_be_replaced(app: FastAPI, settings: Settings, sign_up: SignUp):
    api = await sign_up("Ada")
    await store(api, "https://api.example.com")
    assert settings.secret_key
    fresh = new_key()
    lost = LocalVault([decode_key(fresh)])
    both = Settings(_env_file=None, secret_key=fresh, old_secret_keys=[settings.secret_key])
    assert await rekey(app.state.sessionmaker, lost) == (0, 1)
    assert await rekey(app.state.sessionmaker, both.make_vault()) == (1, 0)
    assert await rekey(app.state.sessionmaker, both.make_vault()) == (0, 0)
    async with app.state.sessionmaker() as session:
        assert await session.scalar(text("SELECT key_id FROM credentials")) == lost.key_id
    listed = await api.http.get(f"{api.ws}/credentials")
    assert listed.json()["items"][0]["readable"] is False


async def test_the_rekey_command_works_by_itself(sign_up: SignUp, settings: Settings):
    """In a process of its own, since here the rest of the server is loaded too."""
    api = await sign_up()
    assert (await store(api, "https://api.example.com")).status_code == 201
    assert settings.secret_key
    env = os.environ | {
        "TYR_DATABASE_URL": settings.database_url,
        "TYR_SECRET_KEY": new_key(),
        "TYR_OLD_SECRET_KEYS": json.dumps([settings.secret_key.get_secret_value()]),
    }
    command = [sys.executable, "-m", "tyrantera.harness.rekey"]
    done = await asyncio.to_thread(
        subprocess.run, command, env=env, capture_output=True, text=True, check=False
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.startswith("Encrypted 1 again.")


async def test_a_sealed_secret_opens_only_as_it_was_sealed():
    vault = LocalVault([decode_key(new_key())])
    first, second = await vault.seal(SECRET, b"a"), await vault.seal(SECRET, b"a")
    assert first.data != second.data
    assert await vault.open(first, b"a") == SECRET
    with pytest.raises(CannotOpen):
        await vault.open(first, b"b")


def test_a_wrong_server_key_is_refused_without_showing_it():
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, secret_key="hunter2-hunter2")
    assert "Make one with" in str(caught.value) and "hunter2" not in str(caught.value)
    assert Settings(_env_file=None, secret_key="").make_vault() is None
