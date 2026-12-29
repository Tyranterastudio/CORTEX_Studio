"""The message that reaches reviewers outside the Studio, over real HTTP to a server of the test."""

import asyncio
import base64
import hashlib
import hmac
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import text

from tests.conftest import Api, SignUp
from tests.test_access_keys import ask, release, secret
from tests.test_credentials import everything_stored
from tests.test_reviews import ESCALATES, Start, answer, join, start, waiting
from tests.test_runs import FakeOllama, ollama, run, says
from tests.test_tools import ToolServer, server
from tyrantera.core.config import Settings
from tyrantera.core.vault import LocalVault, decode_key, new_key
from tyrantera.harness import review_webhook
from tyrantera.harness.domain.config import GuardrailStage
from tyrantera.harness.rekey import rekey
from tyrantera.harness.review_webhook import ReviewWebhooks
from tyrantera.harness.reviews import Review
from tyrantera.harness.runtime import webhook
from tyrantera.harness.runtime.engine import ApprovalEvent
from tyrantera.harness.runtime.network import Network
from tyrantera.harness.runtime.webhook import (
    Target,
    WebhookError,
    WebhookKind,
    WebhookSender,
)

__all__ = ["ollama", "server", "start"]

PATH = "/hook/T0/zq7w-secret?sig=a%2Fb"


@pytest.fixture(autouse=True)
async def webhooks(
    app: FastAPI, server: ToolServer, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[ReviewWebhooks]:
    monkeypatch.setattr(review_webhook, "RETRY_SECONDS", (0.01, 0.01))
    found: ReviewWebhooks = app.state.review_webhooks
    before = found.sender
    found.sender = WebhookSender(Network([server.base.removeprefix("http://")]))
    yield found
    await asyncio.gather(*found._tasks, return_exceptions=True)
    found.sender = before


async def store(api: Api, server: ToolServer, kind: str = "own", path: str = PATH) -> Response:
    body = {"kind": kind, "url": server.base + path}
    return await api.http.put(f"{api.ws}/review-webhook", json=body)


async def settings_of(api: Api) -> dict:
    return (await api.http.get(f"{api.ws}/review-webhook")).json()


async def until(condition) -> None:
    async with asyncio.timeout(10):
        while True:
            if condition():
                return
            await asyncio.sleep(0.01)


async def last_of(api: Api) -> dict:
    async with asyncio.timeout(10):
        while True:
            if last := (await settings_of(api))["webhook"]["last"]:
                return last
            await asyncio.sleep(0.01)


async def pair(sign_up: SignUp) -> tuple[Api, Api]:
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await join(ada, eve, "operator")
    return ada, eve


async def test_a_waiting_review_is_announced_once_and_signed(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer, start: Start, caplog
):
    caplog.set_level("DEBUG")
    ada, eve = await pair(sign_up)
    stored = await store(ada, server)
    assert stored.status_code == 200, stored.text
    key = stored.json()["signing_secret"]
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    review = await waiting(ada, eve)
    last = await last_of(ada)
    assert last["ok"] and last["detail"] == "It was delivered."

    [seen] = server.seen
    assert (seen["method"], seen["target"]) == ("POST", PATH)
    headers, body = seen["headers"], json.loads(seen["body"])
    signed = f"{review['id']}.{headers['webhook-timestamp']}.{seen['body']}".encode()
    raw = base64.b64decode(key.removeprefix("whsec_"))
    expected = base64.b64encode(hmac.new(raw, signed, hashlib.sha256).digest()).decode()
    assert headers["webhook-signature"] == f"v1,{expected}"
    assert headers["webhook-id"] == review["id"]
    assert abs(int(headers["webhook-timestamp"]) - time.time()) < 30

    data = body["data"]
    assert body["type"] == "review.waiting"
    assert 0 < data.pop("seconds_left") <= 600 and data.pop("expires_at")
    assert data == {
        "review_id": review["id"], "harness": "Support", "policy": "p0", "stage": "output",
        "started_by": "person",
        "reviews_url": f"http://localhost:5173/w/{ada.workspace_id}/reviews",
    }  # fmt: skip
    # Not what is under review, nor what was found in it, nor who asked.
    for hidden in ("refund", "Hello", "Ada", review["detail"]):
        assert hidden not in seen["body"]
    assert (await answer(ada, eve, review, True)).status_code == 204
    await running
    assert len(server.seen) == 1

    # The address and the signing key are nowhere to be seen afterwards.
    listed = await ada.http.get(f"{ada.ws}/review-webhook")
    audit = await ada.http.get(f"{ada.ws}/audit-events")
    assert listed.json()["webhook"]["host"] == server.base.removeprefix("http://")
    assert "review_webhook.set" in audit.text
    for place in (listed.text, audit.text, caplog.text, await everything_stored(app)):
        assert "zq7w" not in place and key not in place
    assert "zq7w" not in stored.text


async def test_a_run_of_an_application_says_so(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama, server: ToolServer
):
    ada = await sign_up("Ada")
    await store(ada, server)
    harness = await ada.create_harness(config=ESCALATES)
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [says("A refund is due")]
    running = asyncio.create_task(ask(client, harness, key))
    await until(lambda: server.seen)
    assert json.loads(server.seen[0]["body"])["data"]["started_by"] == "application"
    await answer(ada, ada, await waiting(ada, ada), False)
    await running


async def test_a_server_that_hangs_delays_nothing(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer, start: Start, webhooks: ReviewWebhooks
):
    server.answers = [(0, "", "")]
    ada, eve = await pair(sign_up)
    await store(ada, server)
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    review = await waiting(ada, eve)
    await until(lambda: server.seen)
    started = time.monotonic()
    await answer(ada, eve, review, True)
    result = json.loads((await running).text.splitlines()[-1])
    assert result["output"] == "A refund is due"
    # The server is still silent, and stopping does not wait for it either.
    assert webhooks._tasks
    await webhooks.stop()
    assert time.monotonic() - started < 5
    assert not webhooks._tasks and not webhooks._waiting and not webhooks._lanes


@pytest.mark.parametrize("broken", ["load", "announce"])
async def test_a_failure_of_the_notice_is_not_one_of_the_run(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, server: ToolServer, start: Start,
    monkeypatch: pytest.MonkeyPatch, webhooks: ReviewWebhooks, broken: str,
):  # fmt: skip
    def fails(*_: object) -> None:
        raise RuntimeError("broken")

    ada, eve = await pair(sign_up)
    await store(ada, server)
    if broken == "load":
        monkeypatch.setattr(webhooks, "_load", fails)
    else:
        monkeypatch.setattr(app.state.runner.reviews, "_announce", fails)
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    await answer(ada, eve, await waiting(ada, eve), True)
    assert json.loads((await running).text.splitlines()[-1])["output"] == "A refund is due"


async def test_nothing_is_sent_without_a_review(
    sign_up: SignUp, ollama: FakeOllama, server: ToolServer
):
    ada = await sign_up("Ada")
    await store(ada, server)
    ollama.script = [says("A refund is due"), says("Hello")]
    # Nobody else could review it, so it ends at once.
    _, result = await run(ada, ESCALATES)
    assert "nobody else" in result["run"]["error_message"]
    assert not server.seen


def waiting_review(api: Api, harness: dict) -> Review:
    about = ApprovalEvent(
        approval_id=uuid4(), escalated=True, policy="p0", stage=GuardrailStage.output,
        detail="", reason="", text="",
    )  # fmt: skip
    return Review(
        about=about, run_id=uuid4(), workspace_id=api.workspace_id, harness_id=harness["id"],
        revision=1, stage=None, user_id=None, access_key_id=None, asked_at=datetime.now(UTC),
    )  # fmt: skip


async def test_no_notice_once_it_is_answered(
    sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks
):
    ada = await sign_up("Ada")
    await store(ada, server)
    review = waiting_review(ada, await ada.create_harness())
    webhooks.announce(review, lambda: False)
    await until(lambda: not webhooks._tasks)
    # Also when the answer comes while the address is looked up, or between two attempts.
    asked = iter([True, False])
    webhooks.announce(review, lambda: next(asked))
    await until(lambda: not webhooks._tasks)
    assert not server.seen
    server.answers = [(503, "", "")]
    webhooks.announce(review, lambda: not server.seen)
    await until(lambda: not webhooks._tasks)
    assert len(server.seen) == 1
    # What failed before the answer is still told.
    assert "503" in (await last_of(ada))["detail"]


@pytest.mark.parametrize(
    ("status", "extra", "tries", "ok", "detail"),
    [
        (204, "", 1, True, "delivered"),
        (429, "Retry-After: 0\r\n", 3, False, "status 429"),
        (500, "", 3, False, "status 500"),
        (404, "", 1, False, "removed there"),
        (400, "", 1, False, "the right one"),
        (302, "Location: http://127.0.0.1:1/\r\n", 1, False, "redirect"),
    ],
)
async def test_what_is_tried_again(
    sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks,
    status: int, extra: str, tries: int, ok: bool, detail: str,
):  # fmt: skip
    ada = await sign_up("Ada")
    await store(ada, server, "slack")
    server.answers = [(status, "zq7w says the server", extra)]
    webhooks.announce(waiting_review(ada, await ada.create_harness()), lambda: True)
    await until(lambda: not webhooks._tasks)
    assert len(server.seen) == tries
    last = await last_of(ada)
    assert last["ok"] == ok and detail in last["detail"] and "zq7w" not in last["detail"]


@pytest.mark.parametrize(("kind", "tries"), [("own", 3), ("discord", 1)])
async def test_a_chat_is_not_told_twice_when_an_answer_is_lost(
    sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks,
    monkeypatch: pytest.MonkeyPatch, kind: str, tries: int,
):  # fmt: skip
    monkeypatch.setattr(webhook, "SEND_SECONDS", 0.3)
    server.answers = [(0, "", "")]
    ada = await sign_up("Ada")
    await store(ada, server, kind)
    webhooks.announce(waiting_review(ada, await ada.create_harness()), lambda: True)
    await until(lambda: not webhooks._tasks)
    assert len(server.seen) == tries
    # The same id each time, so that one's own server can tell.
    assert len({s["headers"].get("webhook-id") for s in server.seen}) == 1
    assert "too long" in (await last_of(ada))["detail"]


async def test_a_crowd_is_bounded_and_admins_are_told(
    sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks
):
    ada, bob = await sign_up("Ada"), await sign_up("Bob")
    await store(ada, server)
    await store(bob, server, path="/bob")
    harness = await ada.create_harness()
    for _ in range(review_webhook.MAX_WAITING_PER_WORKSPACE + 5):
        webhooks.announce(waiting_review(ada, harness), lambda: True)
    # Another workspace still gets in.
    webhooks.announce(waiting_review(bob, await bob.create_harness()), lambda: True)
    await until(lambda: not webhooks._tasks)
    targets = [s["target"] for s in server.seen]
    assert targets.count(PATH) == review_webhook.MAX_WAITING_PER_WORKSPACE
    assert targets.count("/bob") == 1
    assert "left out" in (await last_of(ada))["detail"]
    assert (await last_of(bob))["ok"]


async def test_the_test_button_reports_what_happened(sign_up: SignUp, server: ToolServer):
    ada = await sign_up("Ada")
    url = f"{ada.ws}/review-webhook/test"
    assert (await ada.http.post(url)).status_code == 404
    await store(ada, server)
    server.answers = [(200, "", ""), (500, "", "")]
    first, second = (await ada.http.post(url)).json(), (await ada.http.post(url)).json()
    assert (first["ok"], second["ok"]) == (True, False)
    assert "status 500" in second["detail"]
    assert (await last_of(ada)) == second
    # Tried once, because someone is waiting for the result.
    assert len(server.seen) == 2
    assert json.loads(server.seen[0]["body"])["type"] == "webhook.test"
    # A new address starts without the result of the old one.
    await store(ada, server, "teams")
    assert (await settings_of(ada))["webhook"]["last"] is None


async def test_replace_and_remove(app: FastAPI, sign_up: SignUp, server: ToolServer):
    ada = await sign_up("Ada")
    first = (await store(ada, server)).json()
    second = (await store(ada, server)).json()
    assert first["signing_secret"] != second["signing_secret"]
    slack = (await store(ada, server, "slack", "/new")).json()
    assert (slack["signing_secret"], slack["webhook"]["kind"]) == (None, "slack")
    await ada.http.post(f"{ada.ws}/review-webhook/test")
    assert [s["target"] for s in server.seen] == ["/new"]
    assert "webhook-signature" not in server.seen[0]["headers"]
    assert (await ada.http.delete(f"{ada.ws}/review-webhook")).status_code == 204
    assert (await ada.http.delete(f"{ada.ws}/review-webhook")).status_code == 404
    assert (await settings_of(ada))["webhook"] is None
    log = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    actions = [e["action"] for e in log if e["action"].startswith("review_webhook")]
    assert actions == ["review_webhook.removed", *["review_webhook.set"] * 3]


async def test_only_those_who_manage_the_workspace(sign_up: SignUp, server: ToolServer):
    ada, dev, zoe = await sign_up("Ada"), await sign_up("Dev"), await sign_up("Zoe")
    await store(ada, server)
    await join(ada, dev, "operator")
    path = f"{ada.ws}/review-webhook"
    for person, status in ((dev, 403), (zoe, 404)):
        for method, end in (("GET", ""), ("PUT", ""), ("DELETE", ""), ("POST", "/test")):
            body = {"kind": "own", "url": "https://hooks.example.com/x"}
            answered = await person.http.request(method, path + end, json=body)
            assert answered.status_code == status, (method, end)
    assert (await settings_of(zoe))["webhook"] is None
    assert not server.seen


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/zq7w",
        "ftp://hooks.example.com/zq7w",
        "https://me:zq7w@hooks.example.com/",
        "https://hooks.example.com/#zq7w",
        "https://hooks.example.com/zq7w x",
        "https://hooks.example.com/zq7w\r\nX-Evil: 1",
        "https://xn--zq7w-.example:bad/",
        "zq7w",
        "https://hooks.example.com/zq7w" + "x" * 2_000,
    ],
)
async def test_what_cannot_be_stored(sign_up: SignUp, url: str):
    ada = await sign_up("Ada")
    body = {"kind": "slack", "url": url}
    refused = await ada.http.put(f"{ada.ws}/review-webhook", json=body)
    assert refused.status_code == 422
    assert "zq7w" not in refused.text


@pytest.mark.parametrize(
    "found", ["127.0.0.1", "10.0.0.8", "169.254.169.254", "::1", "::ffff:10.0.0.1", "100.64.0.1"]
)
async def test_private_addresses_get_nothing(
    sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks, found: str
):
    async def resolve(_host: str, _port: int) -> list[str]:
        return [found]

    webhooks.sender = WebhookSender(Network([], resolve))
    ada = await sign_up("Ada")
    port = server.base.rpartition(":")[2]
    body = {"kind": "own", "url": f"https://inside.example:{port}/zq7w"}
    assert (await ada.http.put(f"{ada.ws}/review-webhook", json=body)).status_code == 200
    result = (await ada.http.post(f"{ada.ws}/review-webhook/test")).json()
    assert not result["ok"] and "private network" in result["detail"]
    assert "TYR_TOOL_PRIVATE_HOSTS" in result["detail"] and "zq7w" not in result["detail"]
    assert not server.seen


async def test_the_connection_goes_to_the_address_that_was_checked(server: ToolServer):
    port = int(server.base.rpartition(":")[2])
    asked = []

    async def resolve(host: str, _port: int) -> list[str]:
        asked.append(host)
        return ["127.0.0.1"]

    network = Network([f"hooks.test:{port}"], resolve)
    target = Target(WebhookKind.slack, f"http://hooks.test:{port}/x")
    assert await WebhookSender(network).send(target, "1", {})
    assert asked == ["hooks.test"]
    assert server.seen[0]["headers"]["host"] == f"hooks.test:{port}"


async def test_plain_http_needs_the_host_to_be_allowed_still(server: ToolServer):
    with pytest.raises(WebhookError, match="not https"):
        await WebhookSender(Network([])).send(Target(WebhookKind.own, server.base), "1", {})
    assert not server.seen


async def test_without_a_server_key_nothing_is_stored(
    app: FastAPI, sign_up: SignUp, server: ToolServer
):
    ada = await sign_up("Ada")
    vault, app.state.vault = app.state.vault, None
    try:
        refused = await store(ada, server)
        assert refused.json()["error"]["code"] == "no_secret_key"
        assert (await settings_of(ada))["can_store"] is False
    finally:
        app.state.vault = vault


async def test_an_address_moved_to_another_row_does_not_open(
    app: FastAPI, sign_up: SignUp, server: ToolServer
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await store(ada, server)
    await store(eve, server, path="/eve")
    async with app.state.sessionmaker() as session:
        await session.execute(
            text(
                "UPDATE review_webhooks SET sealed = (SELECT sealed FROM review_webhooks"
                " WHERE workspace_id = :theirs) WHERE workspace_id = :own"
            ),
            {"theirs": ada.workspace_id, "own": eve.workspace_id},
        )
        await session.commit()
    result = (await eve.http.post(f"{eve.ws}/review-webhook/test")).json()
    assert not result["ok"] and "cannot be read" in result["detail"]
    assert not server.seen


async def test_the_server_key_can_be_replaced(
    app: FastAPI, settings: Settings, sign_up: SignUp, server: ToolServer, webhooks: ReviewWebhooks
):
    ada = await sign_up("Ada")
    await store(ada, server)
    assert settings.secret_key
    fresh = new_key()
    lost = LocalVault([decode_key(fresh)])
    both = Settings(_env_file=None, secret_key=fresh, old_secret_keys=[settings.secret_key])
    assert await rekey(app.state.sessionmaker, lost) == (0, 1)
    assert (await settings_of(ada))["webhook"]["readable"] is True
    assert await rekey(app.state.sessionmaker, both.make_vault()) == (1, 0)
    assert await rekey(app.state.sessionmaker, both.make_vault()) == (0, 0)
    assert (await settings_of(ada))["webhook"]["readable"] is False
    before, webhooks._vault = webhooks._vault, lost
    try:
        assert (await ada.http.post(f"{ada.ws}/review-webhook/test")).json()["ok"]
    finally:
        webhooks._vault = before
