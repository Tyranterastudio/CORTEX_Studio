"""Runs that a policy hands to someone other than the person who started them."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from tests.conftest import Api, SignUp
from tests.test_access_keys import ask, release, secret
from tests.test_guardrails import policy
from tests.test_judgement import decisions, guarded, verdict
from tests.test_runs import FakeOllama, ollama, run, says
from tests.test_tools import ToolServer, server, tool
from tyrantera.harness import reviews as reviews_module

__all__ = ["ollama", "server"]

ESCALATES = guarded(policy("prohibited_content", then="escalate", terms=["refund"]))


async def join(ada: Api, member: Api, role: str) -> None:
    body = {"email": member.me["user"]["email"] if "user" in member.me else member.me["email"]}
    added = await ada.http.post(f"{ada.ws}/members", json={**body, "role": role})
    assert added.is_success, added.text


async def waiting(ada: Api, reviewer: Api) -> dict:
    """The one review that is open, once there is one."""
    async with asyncio.timeout(10):
        while True:
            found = (await reviewer.http.get(f"{ada.ws}/reviews")).json()
            if found:
                [review] = found
                return review
            await asyncio.sleep(0.01)


async def answer(ada: Api, reviewer: Api, review: dict, approved: bool) -> Response:
    url = f"{ada.ws}/reviews/{review['id']}"
    return await reviewer.http.post(url, json={"approved": approved})


Start = Callable[..., Awaitable[asyncio.Task[Response]]]


@pytest.fixture
async def start() -> AsyncIterator[Start]:
    tasks = []

    async def _start(ada: Api, cfg: dict = ESCALATES) -> asyncio.Task[Response]:
        harness = await ada.create_harness(config=cfg)
        url = f"{ada.ws}/harnesses/{harness['id']}/runs"
        body = {"values": {"user_message": "Hello"}}
        tasks.append(asyncio.create_task(ada.http.post(url, json=body)))
        return tasks[-1]

    yield _start
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("approved", [True, False])
async def test_a_reviewer_decides_and_the_audit_log_says_who(
    sign_up: SignUp, ollama: FakeOllama, start: Start, approved: bool
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await join(ada, eve, "operator")
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    review = await waiting(ada, eve)
    assert (review["harness_name"], review["started_by"]) == ("Support", "Ada")
    assert (review["policy"], review["by_application"]) == ("p0", False)
    assert 0 < review["seconds_left"] <= reviews_module.REVIEW_SECONDS
    # The list says only what was found. The text is asked for by itself.
    assert "refund is due" not in json.dumps(review)
    content = (await eve.http.get(f"{ada.ws}/reviews/{review['id']}")).json()
    assert content == {"text": "A refund is due", "reason": ""}

    assert (await answer(ada, eve, review, approved)).status_code == 204
    assert (await answer(ada, eve, review, not approved)).status_code == 404
    events = [json.loads(line) for line in (await running).text.splitlines()]
    result = events[-1]
    assert result["output"] == ("A refund is due" if approved else None)
    assert decisions(result) == ["escalated", "approved" if approved else "declined"]
    assert result["run"]["error_code"] == (None if approved else "policy_blocked")
    # Not even a glimpse of it before the answer, and nothing of it is stored.
    assert not [e for e in events if e["type"] == "delta"]
    assert "refund is due" not in json.dumps(result["run"])

    log = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    [entry] = [e for e in log if e["action"].startswith("review.")]
    assert entry["action"] == ("review.approved" if approved else "review.declined")
    assert (entry["actor_name"], entry["details"]["run"]) == ("Eve", review["run_id"])


async def test_only_another_reviewer_of_the_workspace_can_answer(
    sign_up: SignUp, ollama: FakeOllama, start: Start
):
    ada, eve, dan, zoe = [await sign_up(n) for n in ("Ada", "Eve", "Dan", "Zoe")]
    await join(ada, eve, "admin")
    await join(ada, dan, "developer")
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    review = await waiting(ada, eve)
    url = f"{ada.ws}/reviews/{review['id']}"

    # Whoever started it neither sees it nor answers it, by this way or the other.
    assert (await ada.http.get(f"{ada.ws}/reviews")).json() == []
    assert (await ada.http.get(url)).status_code == 404
    assert (await answer(ada, ada, review, True)).status_code == 404
    own = f"{ada.ws}/runs/{review['run_id']}/approvals/{review['id']}"
    for person in (ada, eve):
        assert (await person.http.post(own, json={"approved": True})).status_code == 404
    # A role without the permission, and someone from another workspace.
    for person, status in ((dan, 403), (zoe, 404)):
        assert (await person.http.get(f"{ada.ws}/reviews")).status_code == status
        assert (await person.http.get(url)).status_code == status
        assert (await answer(ada, person, review, True)).status_code == status
    assert (await zoe.http.get(f"{zoe.ws}/reviews/{review['id']}")).status_code == 404
    assert (
        await zoe.http.post(f"{zoe.ws}/reviews/{review['id']}", json={"approved": True})
    ).status_code == 404
    assert not running.done()
    assert (await answer(ada, eve, review, True)).status_code == 204
    await running


async def test_with_nobody_else_to_ask_it_stops_at_once(sign_up: SignUp, ollama: FakeOllama):
    ada, dan = await sign_up("Ada"), await sign_up("Dan")
    await join(ada, dan, "developer")
    ollama.script = [says("A refund is due")]
    _, result = await run(ada, ESCALATES)
    assert result["output"] is None
    assert "nobody else to review it" in result["run"]["error_message"]


async def test_no_answer_in_time_stops_the_run(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(reviews_module, "REVIEW_SECONDS", 0.05)
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await join(ada, eve, "owner")
    ollama.script = [verdict(True)]
    _, result = await run(ada, guarded(policy("prompt_injection", "input", "escalate")))
    assert "No reviewer answered" in result["run"]["error_message"]
    assert decisions(result) == ["escalated", "declined"]
    assert not app.state.runner.reviews._open


async def test_a_run_that_stops_takes_its_review_with_it(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, start: Start
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await join(ada, eve, "owner")
    ollama.script = [says("A refund is due")]
    await start(ada)
    review = await waiting(ada, eve)
    [task] = app.state.runner._tasks
    task.cancel()
    await asyncio.wait({task})
    assert (await answer(ada, eve, review, True)).status_code == 404
    assert (await eve.http.get(f"{ada.ws}/reviews")).json() == []


async def test_an_answer_that_cannot_be_recorded_lets_nothing_through(
    sign_up: SignUp, ollama: FakeOllama, start: Start, monkeypatch: pytest.MonkeyPatch
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    await join(ada, eve, "owner")
    ollama.script = [says("A refund is due")]
    running = await start(ada)
    review = await waiting(ada, eve)

    def fails(*_: object, **__: object) -> None:
        raise RuntimeError("no database")

    monkeypatch.setattr("tyrantera.harness.review_api.audit.record", fails)
    with pytest.raises(RuntimeError):
        await answer(ada, eve, review, True)
    result = json.loads((await running).text.splitlines()[-1])
    assert result["output"] is None
    assert decisions(result) == ["escalated", "declined"]


async def test_a_reviewer_answers_for_an_application(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=ESCALATES)
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [says("A refund is due")]
    running = asyncio.create_task(ask(client, harness, key, stream=True))
    # Nobody in the workspace started it, so its only owner can answer.
    review = await waiting(ada, ada)
    assert review["by_application"] and review["started_by"]
    assert review["release_stage"] == "production"
    assert (await answer(ada, ada, review, True)).status_code == 204
    events = [json.loads(line) for line in (await running).text.splitlines()]
    assert [e["type"] for e in events] == ["started", "waiting", "result"]
    assert events[-1]["run"]["output"] == "A refund is due"


async def test_a_tool_test_is_no_way_round_a_reviewer(sign_up: SignUp, server: ToolServer):
    ada = await sign_up("Ada")
    held = policy("prohibited_content", "tool", "escalate", terms=["gold"])
    harness = await ada.create_harness(config=guarded(held, tools={"items": [tool(server)]}))
    url = f"{ada.ws}/harnesses/{harness['id']}/tools/order/test"
    tested = (await ada.http.post(url, json={"arguments": {"id": "gold"}})).json()
    assert tested["event"]["status"] == "refused"
    assert "a reviewer would decide" in tested["event"]["detail"]
    assert not server.seen
