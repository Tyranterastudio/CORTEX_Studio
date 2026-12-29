"""Applications calling a harness with a key, and what a key cannot do."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update

from tests.conftest import Api, SignUp
from tests.test_releases import release, to, two_revisions
from tests.test_runs import FakeOllama, config, ollama, says
from tyrantera.core.errors import TooManyRequests
from tyrantera.core.rate import RateLimit
from tyrantera.harness.models import AccessKey

__all__ = ["ollama"]

HI = {"values": {"user_message": "Hi"}}


def keys_url(ada: Api, harness: dict) -> str:
    return f"{ada.ws}/harnesses/{harness['id']}/access-keys"


async def make(ada: Api, harness: dict, **changed) -> httpx.Response:
    body = {"name": "Web shop", "stage": "production", "expires_in_days": None} | changed
    return await ada.http.post(keys_url(ada, harness), json=body)


async def secret(ada: Api, harness: dict, **changed) -> str:
    made = await make(ada, harness, **changed)
    assert made.status_code == 201, made.text
    return made.json()["secret"]


async def ask(client: AsyncClient, harness: dict, key: str, **changed) -> httpx.Response:
    return await client.post(
        f"/v1/harnesses/{harness['id']}/runs",
        json=HI | changed,
        headers={"Authorization": f"Bearer {key}"},
    )


async def test_an_application_runs_what_is_in_production(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    key = await secret(ada, harness)
    empty = await ask(client, harness, key)
    assert (empty.status_code, empty.json()["error"]["code"]) == (404, "not_found")

    await release(ada, harness, 1)
    ollama.script = [says("Hello"), says("Hello again")]
    answer = await ask(client, harness, key)
    assert answer.status_code == 200, answer.text
    run = answer.json()
    assert (run["status"], run["output"], run["error"]) == ("completed", "Hello", None)
    assert (run["revision"], run["stage"], run["input_tokens"]) == (1, "production", 20)

    # The next release needs no change in the application.
    await release(ada, harness, 2)
    assert (await ask(client, harness, key)).json()["revision"] == 2

    listed = (await ada.http.get(keys_url(ada, harness))).json()
    assert listed[0]["last_used_at"] is not None
    assert key.endswith(listed[0]["ending"])
    assert key not in json.dumps(listed)
    runs = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/runs")).json()["items"]
    assert {r["access_key_id"] for r in runs} == {listed[0]["id"]}


async def test_a_person_can_ask_again_what_an_application_asked(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    cfg = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}")).json()["config"]
    cfg["observability"]["capture_content"] = True
    harness = (await ada.save(harness | {"head_revision": 2}, cfg)).json()
    await release(ada, harness, 3)
    ollama.script = [says("Hello"), says("Hi")]
    run = (await ask(client, harness, await secret(ada, harness))).json()
    # Production moves on. The run is asked again on the revision it had.
    await release(ada, harness, 1)
    runs = f"{ada.ws}/harnesses/{harness['id']}/runs"
    request = (await ada.http.get(f"{runs}/{run['id']}")).json()["content"]["request"]
    assert "request" not in run and request["values"] == HI["values"]
    body = {"revision": run["revision"], "values": request["values"]}
    again = json.loads((await ada.http.post(runs, json=body)).text.splitlines()[-1])["run"]
    assert (again["revision"], again["stage"], again["access_key_id"]) == (3, None, None)
    assert ollama.asked[0] == ollama.asked[1]


async def test_a_stream_keeps_the_inner_workings_to_itself(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [says("Hello")]
    answer = await ask(client, harness, key, stream=True)
    events = [json.loads(line) for line in answer.text.splitlines()]
    assert {e["type"] for e in events} == {"started", "delta", "result"}
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "Hello"
    assert events[-1]["run"]["output"] == "Hello"
    assert "steps" not in events[-1]["run"]


async def test_a_failed_run_says_so(sign_up: SignUp, client: AsyncClient, ollama: FakeOllama):
    ada = await sign_up()
    harness = await ada.create_harness(
        config=config(reliability={"failure_message": "Try again later."})
    )
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [httpx.Response(400, json={"error": "no"})]
    run = (await ask(client, harness, key)).json()
    assert run["status"] == "failed"
    assert run["output"] is None
    assert run["error"]["code"]
    assert run["failure_message"] == "Try again later."


async def test_what_needs_approval_is_declined_at_once(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up()
    held = {
        "id": "no-secrets",
        "kind": "prohibited_content",
        "stage": "output",
        "enforcement": "require_approval",
        "settings": {"terms": ["secret"]},
    }
    harness = await ada.create_harness(config=config(guardrails={"policies": [held]}))
    await release(ada, harness, 1)
    key = await secret(ada, harness)
    ollama.script = [says("It is a secret")]
    run = (await ask(client, harness, key)).json()
    assert run["error"]["code"] == "policy_blocked"
    assert run["output"] is None


@pytest.mark.parametrize("how", ["revoked", "expired"])
async def test_a_key_stops_working(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama, app: FastAPI, how: str
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    made = (await make(ada, harness, expires_in_days=1)).json()
    if how == "revoked":
        url = f"{keys_url(ada, harness)}/{made['key']['id']}"
        assert (await ada.http.delete(url)).status_code == 204
        assert (await ada.http.delete(url)).status_code == 204
    else:
        async with app.state.sessionmaker() as session:
            await session.execute(update(AccessKey).values(expires_at=datetime.now(UTC)))
            await session.commit()
    refused = await ask(client, harness, made["secret"])
    assert refused.status_code == 401
    assert how in refused.json()["error"]["message"]
    assert refused.headers["WWW-Authenticate"] == "Bearer"
    assert ollama.asked == []


async def test_a_key_opens_one_stage_of_one_harness(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada = await sign_up()
    harness, other = await two_revisions(ada), await two_revisions(ada)
    await release(ada, harness, 1)
    await release(ada, other, 1)
    await to(ada, harness, "staging", 2)
    key = await secret(ada, harness, stage="staging")

    assert (await ask(client, other, key)).status_code == 404
    ollama.script = [says("Hello")]
    # A body cannot choose another stage.
    run = (await ask(client, harness, key, stage="production")).json()
    assert (run["stage"], run["revision"]) == ("staging", 2)

    # Nor another model. Only a person who tests a harness can.
    ollama.script = [says("Hello")]
    run = (await ask(client, harness, key, model="nope")).json()
    assert (run["status"], run["revision"]) == ("completed", 2)
    assert ollama.asked[0]["model"] == ollama.asked[1]["model"]

    # Nothing else takes a key, and this takes nothing else.
    headers = {"Authorization": f"Bearer {key}"}
    for url in ("/v1/me", f"{ada.ws}/harnesses/{harness['id']}", keys_url(ada, harness)):
        assert (await client.get(url, headers=headers)).status_code == 401
    run_url = f"/v1/harnesses/{harness['id']}/runs"
    assert (await ada.http.post(run_url, json=HI)).status_code == 401
    for wrong in ("tyr_nope", key[:-1], key + "x"):
        assert (await ask(client, harness, wrong)).status_code == 401


@pytest.mark.parametrize(
    ("role", "staging", "production"),
    [("operator", 201, 201), ("developer", 201, 403), ("evaluator", 403, 403)],
)
async def test_who_may_make_and_revoke_keys(
    sign_up: SignUp, role: str, staging: int, production: int
):
    ada, bob = await sign_up("ada"), await sign_up("bob")
    harness = await two_revisions(ada)
    await ada.http.post(f"{ada.ws}/members", json={"email": "bob@example.com", "role": role})
    bob.ws = ada.ws
    for stage, status in (("staging", staging), ("production", production)):
        assert (await make(bob, harness, stage=stage)).status_code == status
        made = (await make(ada, harness, stage=stage)).json()["key"]
        revoked = await bob.http.delete(f"{keys_url(ada, harness)}/{made['id']}")
        assert revoked.status_code == (204 if status == 201 else 403)


async def test_keys_stay_in_their_workspace(sign_up: SignUp):
    ada, eve = await sign_up("ada"), await sign_up("eve")
    harness = await two_revisions(ada)
    made = (await make(ada, harness)).json()["key"]
    own = await two_revisions(eve)
    assert (await eve.http.get(keys_url(ada, harness))).status_code == 404
    assert (await make(eve, harness)).status_code == 404
    assert (await eve.http.delete(f"{keys_url(eve, own)}/{made['id']}")).status_code == 404


async def test_the_key_is_not_stored(sign_up: SignUp, app: FastAPI):
    ada = await sign_up()
    harness = await two_revisions(ada)
    response = await make(ada, harness)
    assert response.headers["Cache-Control"] == "no-store"
    key = response.json()["secret"]
    async with app.state.sessionmaker() as session:
        row = await session.scalar(select(AccessKey))
    stored = [str(getattr(row, c.name)) for c in AccessKey.__table__.columns]
    assert not any(key in value for value in stored)
    log = (await ada.http.get(f"{ada.ws}/audit-events")).text
    assert "access_key.created" in log
    assert key not in log


async def test_a_key_has_its_own_pace(sign_up: SignUp, client: AsyncClient, ollama: FakeOllama):
    ada = await sign_up()
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    slow = await secret(ada, harness, runs_per_minute=1)
    other = await secret(ada, harness)
    ollama.script = [says("One"), says("Two")]
    assert (await ask(client, harness, slow)).status_code == 200
    refused = await ask(client, harness, slow)
    assert (refused.status_code, refused.json()["error"]["code"]) == (429, "rate_limited")
    assert 0 < int(refused.headers["Retry-After"]) <= 60
    assert (await ask(client, harness, other)).status_code == 200


def test_the_pace_frees_up_after_a_minute():
    now = [0.0]
    rate, who = RateLimit(lambda: now[0]), uuid.uuid4()
    rate.count(who, 2)
    now[0] = 30
    rate.count(who, 2)
    with pytest.raises(TooManyRequests) as refused:
        rate.count(who, 2)
    assert refused.value.headers == {"Retry-After": "30"}
    now[0] = 60
    rate.count(who, 2)


async def test_an_archived_harness_refuses_its_keys(sign_up: SignUp, client: AsyncClient):
    ada = await sign_up()
    harness = await two_revisions(ada)
    await to(ada, harness, "staging", 1)
    made = (await make(ada, harness, stage="staging", expires_in_days=30)).json()
    expires = datetime.fromisoformat(made["key"]["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=29) < expires <= timedelta(days=30)
    archived = await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/archive")
    assert archived.status_code == 200
    assert (await ask(client, harness, made["secret"])).status_code == 409
    assert (await make(ada, harness)).status_code == 409
    url = f"{keys_url(ada, harness)}/{made['key']['id']}"
    assert (await ada.http.delete(url)).status_code == 204
