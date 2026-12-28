"""Test cases, how a run is judged against them, and evaluations over the API."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from tests.conftest import Api, SignUp
from tests.test_runs import FakeOllama, config, ndjson, ollama, says
from tyrantera.harness.domain.config import Evaluation as Bars
from tyrantera.harness.domain.evaluation import (
    CaseChange,
    CaseContent,
    Observed,
    ResultStatus,
    Scored,
    against_bars,
    changes,
    judge,
    recommend,
    summarise,
)
from tyrantera.harness.models import Evaluation, EvaluationResult
from tyrantera.harness.runtime import evaluator

__all__ = ["ollama"]


def seen(output: str | None = "Hello Ada", **changed) -> Observed:
    fields = {
        "completed": output is not None,
        "output": output,
        "error_code": None if output is not None else "provider_timeout",
        "error_message": None if output is not None else "Too slow.",
        "model": "llama3.2",
        "tools_used": frozenset({"find_order"}),
        "duration_ms": 900,
    }
    return Observed(**{**fields, **changed})


def verdicts(checks: list[dict], observed: Observed) -> list[bool]:
    case = CaseContent(name="a", checks=checks)
    return [r.passed for r in judge(case, observed)][1:]


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        ({"kind": "contains", "text": "hello ADA"}, True),
        ({"kind": "contains", "text": "bye"}, False),
        ({"kind": "not_contains", "text": "ada"}, False),
        ({"kind": "equals", "text": "Hello Ada\n"}, True),
        ({"kind": "equals", "text": "hello ada"}, False),
        ({"kind": "tool_used", "tool": "find_order"}, True),
        ({"kind": "tool_not_used", "tool": "find_order"}, False),
        ({"kind": "tool_not_used", "tool": "refund"}, True),
        ({"kind": "model_used", "model": "qwen3"}, False),
        ({"kind": "max_duration", "ms": 900}, True),
        ({"kind": "max_duration", "ms": 899}, False),
        ({"kind": "field_equals", "path": "a", "value": 1}, False),
    ],
)
def test_checks(check: dict, expected: bool):
    assert verdicts([check], seen()) == [expected]


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        ("items.0.name", "tea", True),
        ("items.1.name", "tea", False),
        ("count", 2, True),
        ("count", "2", False),
        ("paid", 1, False),
        ("paid", True, True),
        ("items", [{"name": "tea"}], True),
        ("none", None, True),
        ("missing", None, False),
    ],
)
def test_a_field_is_compared_by_json_type(path: str, value: object, expected: bool):
    output = '{"items": [{"name": "tea"}], "count": 2.0, "paid": true, "none": null}'
    check = {"kind": "field_equals", "path": path, "value": value}
    assert verdicts([check], seen(output)) == [expected]


def test_a_run_without_a_response_passes_no_text_check():
    checks = [{"kind": "not_contains", "text": "secret"}]
    assert verdicts(checks, seen(None)) == [False]


def test_only_a_guardrail_counts_as_blocked():
    case = CaseContent(name="a", expect="blocked")
    assert judge(case, seen(None, error_code="policy_blocked"))[0].passed
    assert not judge(case, seen(None))[0].passed
    assert not judge(case, seen())[0].passed


def scored(key: str, status: str, ms: int = 100, hash_: str = "h") -> Scored:
    return Scored(key, hash_, ResultStatus(status), None if status == "pending" else ms, 1, 1)


def test_only_cases_that_asked_the_same_thing_are_compared():
    before = [scored("a", "passed"), scored("b", "failed"), scored("c", "passed", hash_="old")]
    before.append(scored("d", "passed"))
    after = [scored("a", "failed"), scored("b", "passed"), scored("c", "failed")]
    after += [scored("d", "pending"), scored("e", "failed")]
    assert changes(after, before) == {
        "a": CaseChange.regressed,
        "b": CaseChange.improved,
        "c": CaseChange.not_comparable,
        "d": CaseChange.not_comparable,
        "e": CaseChange.not_comparable,
    }


def test_the_95th_percentile_is_a_time_that_was_measured():
    summary = summarise([scored(str(n), "passed", ms=n) for n in range(1, 21)])
    assert (summary.p95_duration_ms, summary.average_duration_ms) == (19, 10)
    assert summarise([]).pass_rate is None


def test_what_is_recommended():
    bars = Bars(min_pass_rate=0.5, max_regressions=0, max_p95_latency_ms=100)
    summary = summarise([scored("a", "passed"), scored("b", "failed")])
    assert recommend(against_bars(bars, summary, 0), finished=True) == "ready"
    assert recommend(against_bars(bars, summary, 0), finished=False) == "incomplete"
    assert recommend(against_bars(bars, summary, 1), finished=True) == "not_ready"
    # With nothing to compare with, "no regressions" is unknown, not true.
    assert recommend(against_bars(bars, summary, None), finished=True) == "incomplete"
    assert recommend(against_bars(Bars(), summary, 0), finished=True) == "no_bars"


# Over the API


def case(name: str = "Greets", message: str = "Hello", **more) -> dict:
    return {"name": name, "values": {"user_message": message}, **more}


async def add(ada: Api, harness: dict, *cases: dict) -> list[dict]:
    url = f"{ada.ws}/harnesses/{harness['id']}/cases"
    response = await ada.http.post(url, json={"cases": list(cases)})
    assert response.status_code == 201, response.text
    return response.json()


async def start(ada: Api, harness: dict, **body) -> httpx.Response:
    return await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/evaluations", json=body)


async def finished(ada: Api, harness: dict, evaluation_id: str, **params) -> dict:
    url = f"{ada.ws}/harnesses/{harness['id']}/evaluations/{evaluation_id}"
    for _ in range(200):
        response = await ada.http.get(url, params=params)
        assert response.status_code == 200, response.text
        if response.json()["status"] != "running":
            return response.json()
        await asyncio.sleep(0.02)
    raise AssertionError("the evaluation did not end")


async def evaluate(ada: Api, harness: dict, **params) -> dict:
    response = await start(ada, harness)
    assert response.status_code == 202, response.text
    return await finished(ada, harness, response.json()["id"], **params)


async def test_cases_are_added_in_order_changed_and_removed(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    first, second = await add(ada, harness, case("One"), case("Two"))
    url = f"{ada.ws}/harnesses/{harness['id']}/cases"
    changed = await ada.http.put(f"{url}/{first['id']}", json=case("Uno"))
    assert changed.json()["name"] == "Uno"
    assert [c["name"] for c in (await ada.http.get(url)).json()] == ["Uno", "Two"]
    assert (await ada.http.delete(f"{url}/{second['id']}")).status_code == 204
    assert [c["id"] for c in (await ada.http.get(url)).json()] == [first["id"]]


async def test_a_bad_case_adds_none(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    url = f"{ada.ws}/harnesses/{harness['id']}/cases"
    blocked = case(expect="blocked", checks=[{"kind": "contains", "text": "x"}])
    for bad in (blocked, case(checks=[{"kind": "guess"}]), case(message="x" * 100_001)):
        response = await ada.http.post(url, json={"cases": [case(), bad]})
        assert response.status_code == 422
    assert (await ada.http.get(url)).json() == []
    await add(ada, harness, *[case()] * 200)
    assert (await ada.http.post(url, json={"cases": [case()]})).status_code == 409


async def test_a_sensitive_value_is_never_stored_in_a_case(sign_up: SignUp):
    ada = await sign_up("Ada")
    variables = [{"name": "token", "type": "string", "sensitive": True}]
    harness = await ada.create_harness(config={"instructions": {"variables": variables}})
    bad = {"name": "a", "values": {"user_message": "x", "token": "hunter2"}}
    url = f"{ada.ws}/harnesses/{harness['id']}/cases"
    response = await ada.http.post(url, json={"cases": [bad]})
    assert response.json()["error"]["code"] == "sensitive_value"
    assert "hunter2" not in response.text


async def test_nobody_outside_the_workspace_reaches_an_evaluation(
    sign_up: SignUp, ollama: FakeOllama
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness, other = await ada.create_harness(config=config()), await eve.create_harness()
    [added] = await add(ada, harness, case())
    ollama.script = [says("Hello")]
    done = await evaluate(ada, harness)
    for path in ("cases", "evaluations", f"evaluations/{done['id']}"):
        theirs = await eve.http.get(f"{ada.ws}/harnesses/{harness['id']}/{path}")
        assert theirs.status_code == 404
    # Naming her own harness does not reach another harness's records either.
    own = f"{eve.ws}/harnesses/{other['id']}"
    assert (await eve.http.get(f"{own}/evaluations/{done['id']}")).status_code == 404
    assert (await eve.http.put(f"{own}/cases/{added['id']}", json=case())).status_code == 404
    assert (await eve.http.delete(f"{own}/cases/{added['id']}")).status_code == 404
    assert (await eve.http.post(f"{own}/evaluations/{done['id']}/cancel")).status_code == 404


async def test_an_evaluation_runs_every_case_and_compares(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    bars = {"min_pass_rate": 0.5, "max_regressions": 0}
    harness = await ada.create_harness(config=config(evaluation=bars))
    greets = [{"kind": "contains", "text": "hello"}]
    await add(ada, harness, case("Greets", checks=greets), case("Broken", "Fail"))

    refused = httpx.Response(400, json={"error": "bad request"})
    ollama.script = [says("Hello\0 there"), refused]
    first = await evaluate(ada, harness)
    assert first["status"] == "completed"
    assert [r["status"] for r in first["results"]] == ["passed", "failed"]
    assert first["results"][0]["output"] == "Hello\N{REPLACEMENT CHARACTER} there"
    assert first["results"][0]["steps"][-1]["state"] == "completed"
    assert first["summary"]["pass_rate"] == 0.5
    assert first["summary"]["average_tokens"] == 25
    assert first["recommendation"] == "incomplete", "nothing to compare with yet"

    ollama.script = [says("Go away"), says("Fine")]
    second = await evaluate(ada, harness, baseline=first["id"])
    assert [r["change"] for r in second["results"]] == ["regressed", "improved"]
    assert second["comparison"]["regressed"] == 1
    assert second["recommendation"] == "not_ready"

    listed = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/evaluations")).json()
    assert [(e["id"], e["passed"], e["total"]) for e in listed] == [
        (second["id"], 1, 2),
        (first["id"], 1, 2),
    ]


async def test_results_keep_the_case_as_it_was(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    [added] = await add(ada, harness, case("Before"))
    ollama.script = [says("Hi")]
    done = await evaluate(ada, harness)
    await ada.http.delete(f"{ada.ws}/harnesses/{harness['id']}/cases/{added['id']}")
    again = await finished(ada, harness, done["id"])
    assert again["results"][0]["case"]["name"] == "Before"


async def test_a_guardrail_that_blocks_can_be_expected(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    policy = {
        "id": "pii",
        "kind": "personal_information",
        "stage": "input",
        "enforcement": "block",
        "severity": "high",
    }
    harness = await ada.create_harness(config=config(guardrails={"policies": [policy]}))
    await add(ada, harness, case("Mail", "I am ada@example.com", expect="blocked"))
    done = await evaluate(ada, harness)
    assert done["results"][0]["status"] == "passed", done
    assert ollama.asked == []


async def test_a_case_that_cannot_run_says_why(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, {"name": "Odd", "values": {"user_message": "x", "gone": "y"}})
    done = await evaluate(ada, harness)
    detail = done["results"][0]["checks"][0]["detail"]
    assert detail == "Some values cannot be used. gone: This variable is not declared."


async def test_a_tool_that_needs_a_person_is_declined(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    tool = {
        "name": "refund",
        "description": "Refunds.",
        "effect": "consequential",
        "approval": "always",
        "handler": {"kind": "http", "method": "POST", "url": "https://example.com/refund"},
    }
    harness = await ada.create_harness(config=config(tools={"items": [tool]}))
    await add(ada, harness, case(checks=[{"kind": "tool_used", "tool": "refund"}]))
    calls = [{"function": {"name": "refund", "arguments": {}}}]
    asks = ndjson(
        {"message": {"role": "assistant", "content": "", "tool_calls": calls}, "done": False},
        {"message": {"content": ""}, "done": True, "done_reason": "stop"},
    )
    ollama.script = [asks, says("I could not.")]
    [result] = (await evaluate(ada, harness))["results"]
    assert result["status"] == "failed"
    assert "declined" in [s.get("status") for s in result["steps"]]


class Slow(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'{"message": {"content": "a"}, "done": false}\n'
        await asyncio.sleep(60)


async def test_one_at_a_time_and_stopping_keeps_what_ran(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    assert (await start(ada, harness)).json()["error"]["code"] == "no_cases"
    await add(ada, harness, case("One"), case("Two"), case("Three"))
    ollama.script = [says("Hi"), httpx.Response(200, stream=Slow())]
    running = (await start(ada, harness)).json()
    url = f"{ada.ws}/harnesses/{harness['id']}/evaluations/{running['id']}"
    async with asyncio.timeout(5):
        while len(ollama.asked) < 2:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert (await start(ada, harness)).json()["error"]["code"] == "evaluation_running"
    assert (await ada.http.post(f"{url}/cancel")).status_code == 204
    done = await finished(ada, harness, running["id"])
    assert done["status"] == "cancelled"
    assert [r["status"] for r in done["results"]] == ["passed", "pending", "pending"]
    assert done["summary"]["pass_rate"] == 1
    assert (await ada.http.post(f"{url}/cancel")).status_code == 409


async def test_another_process_can_stop_it(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(evaluator, "HEARTBEAT_SECONDS", 0.02)
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, case())
    ollama.script = [httpx.Response(200, stream=Slow())]
    running = (await start(ada, harness)).json()
    [task] = app.state.evaluator._tasks.values()
    async with app.state.sessionmaker() as session:
        await session.execute(update(Evaluation).values(status="cancelled"))
        await session.commit()
    await asyncio.wait_for(task, timeout=5)
    assert (await finished(ada, harness, running["id"]))["status"] == "cancelled"


async def test_one_left_by_a_dead_server_reads_as_interrupted_and_blocks_nobody(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, case())
    long_ago = datetime.now(UTC) - timedelta(minutes=5)
    left = Evaluation(
        id=uuid.uuid4(),
        workspace_id=uuid.UUID(ada.workspace_id),
        harness_id=uuid.UUID(harness["id"]),
        revision=1,
        set_id=uuid.uuid4(),
        set_name="Main",
        user_id=uuid.UUID(ada.me["id"]),
        status="running",
        started_at=long_ago,
        heartbeat_at=long_ago,
    )
    async with app.state.sessionmaker() as session:
        session.add(left)
        await session.commit()
    assert (await finished(ada, harness, str(left.id)))["status"] == "interrupted"
    ollama.script = [says("Hi")]
    assert (await evaluate(ada, harness))["status"] == "completed"


async def test_old_responses_are_forgotten_and_verdicts_kept(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, case())
    ollama.script = [says("Old"), says("New")]
    old = await evaluate(ada, harness)
    async with app.state.sessionmaker() as session:
        await session.execute(
            update(Evaluation).values(started_at=datetime.now(UTC) - timedelta(days=31))
        )
        await session.commit()
    await evaluate(ada, harness)
    async with app.state.sessionmaker() as session:
        outputs = set(await session.scalars(select(EvaluationResult.output)))
    assert outputs == {None, "New"}
    assert (await finished(ada, harness, old["id"]))["results"][0]["status"] == "passed"


async def test_an_unfinished_harness_is_not_evaluated(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    await add(ada, harness, case())
    assert (await start(ada, harness)).json()["error"]["code"] == "not_runnable"
