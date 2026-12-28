"""Applications that repeat a call, and that look up a run they started."""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError

from tests.conftest import Api, SignUp
from tests.test_access_keys import HI, keys_url, make, release, secret, two_revisions
from tests.test_guardrails import policy
from tests.test_reviews import waiting
from tests.test_runs import FakeOllama, config, ollama, says
from tyrantera.app import create_app
from tyrantera.core.config import Settings
from tyrantera.core.errors import Invalid
from tyrantera.core.vault import new_key
from tyrantera.harness import idempotency
from tyrantera.harness import launch as launch_module
from tyrantera.harness.models import AccessKey, HarnessRun, IdempotentCall
from tyrantera.harness.runtime import runner as runner_module

__all__ = ["ollama"]


async def ask(
    http: AsyncClient, harness: dict, key: str, name: str | None = "order-7", **changed
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}"}
    if name is not None:
        headers["Idempotency-Key"] = name
    return await http.post(
        f"/v1/harnesses/{harness['id']}/runs", json=HI | changed, headers=headers
    )


async def look_up(http: AsyncClient, harness: dict, key: str, run_id: str) -> httpx.Response:
    url = f"/v1/harnesses/{harness['id']}/runs/{run_id}"
    return await http.get(url, headers={"Authorization": f"Bearer {key}"})


def refusal(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


async def released(sign_up: SignUp, name: str = "ada", **modules) -> tuple[Api, dict, str]:
    ada = await sign_up(name)
    harness = await ada.create_harness(config=config(**modules))
    await release(ada, harness, 1)
    return ada, harness, await secret(ada, harness)


async def rows(app: FastAPI) -> list[IdempotentCall]:
    async with app.state.sessionmaker() as session:
        return list(await session.scalars(select(IdempotentCall)))


async def age(app: FastAPI, **moved: timedelta) -> None:
    """As if the row had been written that much earlier."""
    async with app.state.sessionmaker() as session:
        columns = {k: getattr(IdempotentCall, k) - by for k, by in moved.items()}
        await session.execute(update(IdempotentCall).values(columns))
        await session.commit()


async def until(reached: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(20):
        while True:
            if await reached():
                return
            await asyncio.sleep(0.02)


class Gate:
    """A model that answers when told to."""

    def __init__(self, app: FastAPI) -> None:
        self.open, self.asked = asyncio.Event(), asyncio.Event()
        self.calls = 0
        self._inner = app.state.ollama
        app.state.runner.providers = {"ollama": self}

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def stream(self, request):
        self.calls += 1
        self.asked.set()
        await self.open.wait()
        async for part in self._inner.stream(request):
            yield part


async def all_but_one(calls: list[asyncio.Task]) -> None:
    for _, ended in zip(calls[1:], asyncio.as_completed(calls), strict=False):
        await ended


async def once_done(*call, **changed) -> httpx.Response:
    """The answer to a repeat, asked for until the first call has ended."""
    answers = []

    async def ended() -> bool:
        answers.append(await ask(*call, **changed))
        return answers[-1].status_code != 409

    await until(ended)
    return answers[-1]


# Repeats


async def test_a_repeat_gets_the_first_answer(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Héllo\0 there")]
    first = await ask(client, harness, key)
    assert first.json()["output"] == "Héllo\0 there"
    assert "Idempotency-Replayed" not in first.headers
    for _ in range(2):
        repeat = await ask(client, harness, key)
        assert (repeat.status_code, repeat.json()) == (200, first.json())
        assert repeat.headers["Idempotency-Replayed"] == "true"
    assert len(ollama.asked) == 1


async def test_a_run_that_failed_is_repeated_as_it_ended(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    _, harness, key = await released(sign_up, reliability={"failure_message": "Later."})
    ollama.script = [httpx.Response(400, json={"error": "no"})]
    first = (await ask(client, harness, key)).json()
    assert (first["status"], first["failure_message"]) == ("failed", "Later.")
    assert (await ask(client, harness, key)).json() == first


async def test_calls_that_arrive_together_run_once(
    sign_up: SignUp, app: FastAPI, ollama, settings: Settings
):
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello")]
    # Two servers on one database, so nothing in memory can be what tells the calls apart.
    second = create_app(settings)
    async with second.router.lifespan_context(second):
        second.state.runner.providers = app.state.runner.providers
        clients = [
            AsyncClient(transport=ASGITransport(a), base_url="http://test") for a in (app, second)
        ]
        calls = [
            asyncio.create_task(ask(clients[n % 2], harness, key, name="same")) for n in range(24)
        ]
        await asyncio.wait_for(all_but_one(calls), 20)
        gate.open.set()
        answers = await asyncio.gather(*calls)
        for http in clients:
            await http.aclose()
    [ran] = [a for a in answers if a.status_code == 200]
    assert ran.json()["output"] == "Hello"
    assert {refusal(a) for a in answers if a is not ran} == {(409, "call_in_progress")}
    assert gate.calls == 1


async def test_another_body_is_refused(sign_up: SignUp, client: AsyncClient, ollama: FakeOllama):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello"), says("Other")]
    first = await ask(client, harness, key)
    url = f"/v1/harnesses/{harness['id']}/runs"
    headers = {"Authorization": f"Bearer {key}", "Idempotency-Key": "order-7"}
    # The same to the server: other spacing and order, and a default that is spelled out.
    same = '{ "history": [],\n "stream": false, "values": {"user_message": "\\u0048i"} }'
    headers["Content-Type"] = "application/json"
    repeat = await client.post(url, content=same, headers=headers)
    assert repeat.json() == first.json()
    for changed in (
        {"values": {"user_message": "Hi!"}},
        {"history": [{"role": "user", "text": "Earlier"}]},
        {"stream": True},
    ):
        refused = await ask(client, harness, key, **changed)
        assert refusal(refused) == (422, "idempotency_key_reused")
    assert (await ask(client, harness, key, name="order-8")).json()["output"] == "Other"


@pytest.mark.parametrize("name", ["", "x" * 256, "two words", "é", "tab\t."])
async def test_a_key_that_is_not_one(sign_up: SignUp, client: AsyncClient, ollama, name: str):
    _, harness, key = await released(sign_up)
    refused = await client.post(
        f"/v1/harnesses/{harness['id']}/runs",
        json=HI,
        headers=[(b"authorization", f"Bearer {key}".encode()), (b"idempotency-key", name.encode())],
    )
    assert refusal(refused) == (422, "request_invalid")
    ollama.script = [says("Hello")]
    assert (await ask(client, harness, key, name="~" * 255)).status_code == 200


async def test_keys_are_apart(sign_up: SignUp, client: AsyncClient, ollama: FakeOllama):
    ada, harness, key = await released(sign_up)
    other = await ada.create_harness(config=config())
    await release(ada, other, 1)
    _, theirs, foreign = await released(sign_up, "eve")
    ollama.script = [says(str(n)) for n in range(4)]
    callers = [
        (harness, key),
        (harness, await secret(ada, harness)),
        (other, await secret(ada, other)),
        (theirs, foreign),
    ]
    for _ in range(2):
        answers = [(await ask(client, h, k)).json()["output"] for h, k in callers]
        assert answers == ["0", "1", "2", "3"]


async def test_a_repeated_stream_has_only_the_result(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello")]
    first, repeat = [
        [json.loads(line) for line in answer.text.splitlines()]
        for answer in [await ask(client, harness, key, stream=True) for _ in range(2)]
    ]
    assert "delta" in {e["type"] for e in first}
    assert repeat == [first[0], first[-1]]
    assert [e["type"] for e in repeat] == ["started", "result"]
    again = await ask(client, harness, key, stream=True)
    assert again.headers["Idempotency-Replayed"] == "true"
    assert again.headers["Content-Type"].startswith("application/x-ndjson")
    assert again.headers["Cache-Control"] == "no-store"


# Refusals, and calls that do not end as they should


async def test_a_call_that_was_refused_may_run_later(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    ada = await sign_up()
    harness = await two_revisions(ada)
    key = await secret(ada, harness)
    assert refusal(await ask(client, harness, key)) == (404, "not_found")
    await release(ada, harness, 1)
    monkeypatch.setattr(app.state.runner, "_max_concurrent", 0)
    assert refusal(await ask(client, harness, key)) == (429, "too_many_runs")
    monkeypatch.undo()
    assert await rows(app) == []
    ollama.script = [says("Hello")]
    assert (await ask(client, harness, key)).json()["output"] == "Hello"


@pytest.mark.parametrize(
    ("cause", "answered"),
    [
        (Invalid("No key.", code="not_runnable"), (422, "not_runnable")),
        (OperationalError("SELECT", {}, Exception("gone")), (503, "database_unavailable")),
    ],
)
async def test_what_fails_before_the_run_keeps_nothing(
    sign_up: SignUp, client: AsyncClient, ollama, monkeypatch, cause: Exception, answered: tuple
):
    async def fails(*_, **__):
        raise cause

    _, harness, key = await released(sign_up)
    monkeypatch.setattr(launch_module, "require_credentials", fails)
    assert refusal(await ask(client, harness, key)) == answered
    monkeypatch.undo()
    ollama.script = [says("Hello")]
    assert (await ask(client, harness, key)).json()["output"] == "Hello"


async def test_too_fast_is_refused_before_anything_is_kept(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    ada, harness, _ = await released(sign_up)
    key = await secret(ada, harness, runs_per_minute=1)
    ollama.script = [says("Hello"), says("Again")]
    assert (await ask(client, harness, key, name="a")).status_code == 200
    assert refusal(await ask(client, harness, key, name="b")) == (429, "rate_limited")
    app.state.access_key_rate._seen.clear()
    assert (await ask(client, harness, key, name="b")).json()["output"] == "Again"


async def test_a_run_outlives_its_caller(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    """Losing the connection is why callers repeat, so the answer has to be there then."""
    _, harness, key = await released(sign_up)
    for stream in (False, True):
        name = f"call-{stream}"
        gate = Gate(app)
        ollama.script = [says("Hello")]
        first = asyncio.create_task(ask(client, harness, key, name, stream=stream))
        await asyncio.wait_for(gate.asked.wait(), 5)
        first.cancel()
        await asyncio.wait([first])
        refused = await ask(client, harness, key, name, stream=stream)
        assert refusal(refused) == (409, "call_in_progress")
        gate.open.set()
        repeat = await once_done(client, harness, key, name, stream=stream)
        run = json.loads(repeat.text.splitlines()[-1])
        assert (run["run"] if stream else run)["output"] == "Hello"
        assert gate.calls == 1


async def test_stopping_the_server_lets_a_repeat_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    first = asyncio.create_task(ask(client, harness, key))
    await asyncio.wait_for(gate.asked.wait(), 5)
    await app.state.runner.stop()
    assert (await first).json()["status"] == "cancelled"
    gate.open.set()
    ollama.script = [says("Hello")]
    repeat = await ask(client, harness, key)
    assert repeat.json()["output"] == "Hello"
    assert "Idempotency-Replayed" not in repeat.headers


async def test_a_server_that_died_does_not_hold_a_call_for_ever(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello"), says("Again")]
    await ask(client, harness, key)
    async with app.state.sessionmaker() as session:
        # What a process leaves behind that was killed during the run.
        await session.execute(update(IdempotentCall).values(key_id=None, sealed=None))
        await session.commit()
    assert refusal(await ask(client, harness, key)) == (409, "call_in_progress")
    await age(app, alive_at=idempotency.LOST_AFTER)
    other = await ask(client, harness, key, values={"user_message": "Bye"})
    assert refusal(other) == (422, "idempotency_key_reused")
    # Those that find it abandoned at the same moment do not all run it.
    answers = await asyncio.gather(*[ask(client, harness, key) for _ in range(8)])
    assert [a.json()["output"] for a in answers if "Idempotency-Replayed" not in a.headers
            and a.status_code == 200] == ["Again"]  # fmt: skip
    assert len(ollama.asked) == 2


async def test_a_long_run_shows_that_it_is_alive(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    monkeypatch.setattr(idempotency, "RENEW_SECONDS", 0.05)
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello")]
    first = asyncio.create_task(ask(client, harness, key))
    await asyncio.wait_for(gate.asked.wait(), 5)
    await age(app, alive_at=timedelta(minutes=5))
    [before] = await rows(app)

    async def renewed() -> bool:
        return (await rows(app))[0].alive_at > before.alive_at + timedelta(minutes=4)

    await until(renewed)
    assert refusal(await ask(client, harness, key)) == (409, "call_in_progress")
    gate.open.set()
    assert (await first).json()["output"] == "Hello"
    assert gate.calls == 1


async def test_no_connection_is_held_during_the_run(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello")]
    first = asyncio.create_task(ask(client, harness, key))
    await asyncio.wait_for(gate.asked.wait(), 5)
    assert app.state.sessionmaker.kw["bind"].pool.checkedout() == 0
    gate.open.set()
    await first


async def test_a_reviewer_can_answer_after_the_caller_left(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    held = policy("prohibited_content", then="escalate", terms=["refund"])
    ada, harness, key = await released(sign_up, guardrails={"policies": [held]})
    ollama.script = [says("A refund is due")]
    first = asyncio.create_task(ask(client, harness, key))
    review = await waiting(ada, ada)
    first.cancel()
    url = f"{ada.ws}/reviews/{review['id']}"
    assert (await ada.http.post(url, json={"approved": True})).is_success
    answer = await once_done(client, harness, key)
    assert answer.json()["output"] == "A refund is due"


# What is stored


async def everything_stored(app: FastAPI) -> str:
    async with app.state.sessionmaker() as session:
        tables = await session.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        found = [
            str(row)
            for table in tables
            for row in await session.scalars(text(f'SELECT t::text FROM "{table}" t'))  # noqa: S608
        ]
    return "\n".join(found)


def holds(stored: str, word: str) -> bool:
    return word in stored or word.encode().hex() in stored


async def test_nothing_is_stored_without_the_header(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("hunter2"), says("hunter3")]
    said = {"user_message": "s3cret"}
    for stream in (False, True):
        answer = await ask(client, harness, key, None, values=said, stream=stream)
        assert "hunter" in answer.text
    assert await rows(app) == []
    stored = await everything_stored(app)
    assert not any(holds(stored, word) for word in ("hunter", "s3cret"))


@pytest.mark.parametrize("with_vault", [True, False])
async def test_what_is_kept_is_encrypted(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, monkeypatch, with_vault: bool
):
    if not with_vault:
        monkeypatch.setitem(app.state._state, "vault", None)
    _, harness, key = await released(sign_up)
    ollama.script = [says("hunter2")]
    said = {"user_message": "s3cret"}
    first = await ask(client, harness, key, "ada@example.org", values=said)
    [row] = await rows(app)
    if with_vault:
        assert row.key_id == app.state.vault.key_id
    stored = await everything_stored(app)
    # The table was read: the hash is there. Nothing else says what the call was about.
    assert holds(stored, row.body_hash)
    assert not any(holds(stored, w) for w in ("hunter2", "s3cret", "ada@example.org", key))
    # A vault that is set up later does not get in the way.
    monkeypatch.undo()
    assert (await ask(client, harness, key, "ada@example.org", values=said)).json() == first.json()


async def test_an_answer_that_cannot_be_read_is_not_run_again(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("One"), says("Two")]
    await ask(client, harness, key, "one")
    await ask(client, harness, key, "two")
    one, two = sorted(await rows(app), key=lambda r: r.created_at)
    async with app.state.sessionmaker() as session:
        # An answer only opens in its own row.
        await session.execute(
            update(IdempotentCall).where(IdempotentCall.id == one.id).values(sealed=two.sealed)
        )
        await session.commit()
    assert refusal(await ask(client, harness, key, "one")) == (410, "answer_unreadable")
    other = Settings(_env_file=None, environment="test", secret_key=new_key()).make_vault()
    monkeypatch.setitem(app.state._state, "vault", other)
    assert refusal(await ask(client, harness, key, "two")) == (410, "answer_unreadable")
    assert len(ollama.asked) == 2


async def test_text_that_a_policy_blocked_is_not_kept(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama, monkeypatch
):
    _, harness, key = await released(
        sign_up, guardrails={"policies": [policy("prohibited_content", terms=["hunter2"])]}
    )
    kept = []
    seal = app.state.vault.seal

    async def seen(given: str, bound_to: bytes):
        kept.append(given)
        return await seal(given, bound_to)

    monkeypatch.setattr(app.state.vault, "seal", seen)
    ollama.script = [says("It is hunter2")]
    first = (await ask(client, harness, key)).json()
    assert first["error"]["code"] == "policy_blocked"
    [text_kept] = kept
    assert "hunter2" not in text_kept
    # Only what the caller got, so not the steps, tools or model.
    assert json.loads(text_kept) == first


async def test_after_a_day_the_name_is_free_and_the_answer_gone(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("One"), says("Two"), says("Three")]
    await ask(client, harness, key)
    await age(app, created_at=idempotency.KEPT - timedelta(minutes=1))
    assert (await ask(client, harness, key)).json()["output"] == "One"
    await age(app, created_at=timedelta(minutes=2))
    # It counts as gone before it is swept, for another body too.
    second = await ask(client, harness, key, values={"user_message": "New"})
    assert second.json()["output"] == "Two"
    await ask(client, harness, key, "young")
    async with app.state.sessionmaker() as session:
        await session.execute(
            update(IdempotentCall)
            .where(IdempotentCall.created_at < select(func.max(IdempotentCall.created_at))
                   .scalar_subquery())
            .values(created_at=func.now() - idempotency.KEPT - timedelta(seconds=1))
        )  # fmt: skip
        await session.commit()
    sweeping = asyncio.create_task(idempotency.sweep(app.state.sessionmaker))

    async def swept() -> bool:
        return len(await rows(app)) == 1

    await until(swept)
    sweeping.cancel()
    assert (await ask(client, harness, key, "young")).json()["output"] == "Three"


async def test_the_server_sweeps_by_itself(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, settings: Settings
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("One")]
    await ask(client, harness, key)
    await age(app, created_at=idempotency.KEPT + timedelta(seconds=1))
    second = create_app(settings)

    async def swept() -> bool:
        return await rows(app) == []

    async with second.router.lifespan_context(second):
        await until(swept)


async def test_a_database_that_hangs_does_not_hold_the_answer(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, monkeypatch
):
    monkeypatch.setattr(runner_module, "RECORD_SECONDS", 0.2)
    _, harness, key = await released(sign_up)
    gate = Gate(app)
    ollama.script = [says("Hello")]
    first = asyncio.create_task(ask(client, harness, key))
    await asyncio.wait_for(gate.asked.wait(), 5)
    async with app.state.sessionmaker() as other:
        await other.execute(text("LOCK TABLE harness_runs IN ACCESS EXCLUSIVE MODE"))
        gate.open.set()
        async with asyncio.timeout(10):
            assert (await first).json()["output"] == "Hello"
    # Nothing was kept, and it does not say so before the claim is seen to be abandoned.
    assert refusal(await ask(client, harness, key)) == (409, "call_in_progress")


# Looking up a run


@pytest.mark.parametrize("capture", [True, False])
async def test_looking_up_a_run(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama, capture: bool
):
    _, harness, key = await released(
        sign_up,
        observability={"capture_content": capture},
        reliability={"failure_message": "Later."},
    )
    ollama.script = [says("Hello"), httpx.Response(400, json={"error": "no"})]
    good = (await ask(client, harness, key, None)).json()
    bad = (await ask(client, harness, key, None)).json()
    found = await look_up(client, harness, key, good["id"])
    assert found.status_code == 200
    assert found.json() == good | {"output": "Hello" if capture else None}
    assert bad["failure_message"] == "Later."
    assert (await look_up(client, harness, key, bad["id"])).json() == bad


async def test_a_key_sees_only_the_runs_it_started(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada, harness, key = await released(sign_up)
    other = await ada.create_harness(config=config())
    await release(ada, other, 1)
    _, theirs, foreign = await released(sign_up, "eve")
    ollama.script = [says("Hello"), says("Mine")]
    run_id = (await ask(client, harness, key)).json()["id"]
    started = await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/runs", json=HI)
    by_person = json.loads(started.text.splitlines()[-1])["run"]["id"]

    assert (await look_up(client, harness, key, run_id)).status_code == 200
    for where, who, what in (
        (harness, await secret(ada, harness), run_id),
        (other, await secret(ada, other), run_id),
        (other, key, run_id),
        (theirs, foreign, run_id),
        (harness, foreign, run_id),
        (harness, key, by_person),
        (harness, key, str(uuid.uuid4())),
    ):
        assert refusal(await look_up(client, where, who, what)) == (404, "not_found")
    url = f"/v1/harnesses/{harness['id']}/runs/{run_id}"
    assert (await ada.http.get(url)).status_code == 401


@pytest.mark.parametrize("how", ["revoked", "expired"])
async def test_a_key_that_stopped_working_gets_nothing_back(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama, how: str
):
    ada, harness, _ = await released(sign_up)
    made = (await make(ada, harness, expires_in_days=1)).json()
    ollama.script = [says("Hello")]
    run_id = (await ask(client, harness, made["secret"])).json()["id"]
    if how == "revoked":
        await ada.http.delete(f"{keys_url(ada, harness)}/{made['key']['id']}")
    else:
        async with app.state.sessionmaker() as session:
            await session.execute(update(AccessKey).values(expires_at=datetime.now(UTC)))
            await session.commit()
    assert (await ask(client, harness, made["secret"])).status_code == 401
    assert (await look_up(client, harness, made["secret"], run_id)).status_code == 401


async def test_looking_up_has_a_pace_of_its_own(
    sign_up: SignUp, client: AsyncClient, ollama: FakeOllama
):
    ada, harness, _ = await released(sign_up)
    key = await secret(ada, harness, runs_per_minute=2)
    ollama.script = [says("One"), says("Two")]
    run_id = (await ask(client, harness, key, "one")).json()["id"]
    found = [await look_up(client, harness, key, run_id) for _ in range(61)]
    assert [f.status_code for f in found] == [200] * 60 + [429]
    assert "may read 60 runs a minute" in found[-1].json()["error"]["message"]
    assert int(found[-1].headers["Retry-After"]) > 0
    assert (await ask(client, harness, key, "two")).status_code == 200


async def test_a_run_whose_record_is_gone_is_not_found(
    sign_up: SignUp, client: AsyncClient, app: FastAPI, ollama: FakeOllama
):
    _, harness, key = await released(sign_up)
    ollama.script = [says("Hello")]
    first = (await ask(client, harness, key)).json()
    async with app.state.sessionmaker() as session:
        await session.execute(HarnessRun.__table__.delete())
        await session.commit()
    assert (await look_up(client, harness, key, first["id"])).status_code == 404
    # A repeat does not depend on the history.
    assert (await ask(client, harness, key)).json() == first
