"""Traces, stored content, filters and usage."""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from sqlalchemy import select, update

from tests.conftest import Api, SignUp
from tests.test_runs import FakeOllama, config, ollama, says
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.runtime.engine import FailureEvent, RunState, StageEvent, Step
from tyrantera.harness.runtime.guardrails import PolicyEvent
from tyrantera.harness.runtime.toolbox import ToolEvent
from tyrantera.harness.runtime.trace import Span, spans

__all__ = ["ollama"]


def stage(at: int, state: str) -> StageEvent:
    return StageEvent(at_ms=at, state=RunState(state), detail=state)


def shape(found: list[Span]) -> list[tuple]:
    return [(s.parent, s.kind, s.start_ms, s.end_ms, s.failed) for s in found]


def test_a_tool_that_waited_for_a_person_nests_its_parts():
    steps: list[Step] = [
        stage(0, "assembling_context"),
        stage(1, "routing"),
        stage(2, "running"),
        stage(10, "tool_pending"),
        stage(11, "waiting_for_approval"),
        stage(50, "tool_pending"),
        ToolEvent(at_ms=70, tool="find", status="done", attempts=1, duration_ms=18, detail="ok"),
        stage(71, "running"),
        stage(90, "completed"),
    ]
    assert shape(spans(steps, 91)) == [
        (None, "run", 0, 91, False),
        (0, "context", 0, 1, False),
        (0, "routing", 1, 2, False),
        (0, "model", 2, 10, False),
        (0, "tool", 10, 70, False),
        (4, "approval", 11, 50, False),
        (4, "call", 52, 70, False),
        (0, "model", 71, 90, False),
    ]


def test_a_failed_attempt_ends_when_it_failed_and_not_when_the_next_began():
    fails = FailureEvent(at_ms=5, kind="network", model="m", detail="Gone.", then="retry")
    steps: list[Step] = [stage(0, "running"), fails, stage(9, "running"), stage(12, "completed")]
    assert shape(spans(steps, 12))[1:] == [(0, "model", 0, 5, True), (0, "model", 9, 12, False)]


def test_a_blocking_policy_marks_itself_and_the_run():
    policy = PolicyEvent(
        at_ms=3,
        policy="pii",
        kind="personal_information",
        stage="output",
        severity="high",
        decision="blocked",
        detail="Found.",
    )
    found = spans([stage(0, "running"), policy, stage(3, "failed")], 3)
    assert shape(found) == [
        (None, "run", 0, 3, True),
        (0, "model", 0, 3, False),
        (1, "policy", 3, 3, True),
    ]
    assert found[2].name == "pii"


def test_two_refused_calls_are_two_tools():
    refused = ToolEvent(at_ms=4, tool=None, status="refused", detail="Unknown.")
    found = spans([stage(0, "running"), refused, refused, stage(5, "running")], 9)
    assert [s.kind for s in found] == ["run", "model", "tool", "tool", "model"]
    assert found[1].end_ms == 4


def test_a_run_cut_short_still_makes_a_trace():
    assert shape(spans([], 0)) == [(None, "run", 0, 0, False)]


# Over the API


async def go(ada: Api, harness: dict, message: str = "Hello") -> dict:
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    response = await ada.http.post(url, json={"values": {"user_message": message}})
    assert response.status_code == 200, response.text
    return (await ada.http.get(url)).json()["items"][0]


async def trace(ada: Api, harness: dict, run: dict) -> dict:
    response = await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/runs/{run['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_content_is_stored_only_when_asked_for(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    ollama.script = [says("Hi"), says("Hi\0")]
    quiet = await ada.create_harness(config=config())
    assert (await trace(ada, quiet, await go(ada, quiet)))["content"] is None
    keeps = await ada.create_harness(config=config(observability={"capture_content": True}))
    content = (await trace(ada, keeps, await go(ada, keeps)))["content"]
    assert [m["role"] for m in content["messages"]] == ["system", "user"]
    assert content["messages"][-1]["text"] == "Hello"
    assert content["output"] == "Hi\N{REPLACEMENT CHARACTER}"


async def ask(ada: Api, harness: dict, **body) -> dict:
    """Run it and return what its trace keeps of the request."""
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    response = await ada.http.post(url, json=body)
    assert response.status_code == 200, response.text
    assert json.loads(response.text.splitlines()[-1])["recorded"]
    return (await trace(ada, harness, (await ada.http.get(url)).json()["items"][0]))["content"]


async def test_a_stored_run_can_be_asked_again_as_it_was(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    variables = [{"name": "tier", "required": False}, {"name": "facts", "type": "object"}]
    cfg = config(("a", "b"), observability={"capture_content": True})
    cfg["instructions"] = {"system": "{{facts}}", "variables": variables}
    cfg["limits"] = {"max_input_tokens": 600}
    harness = await ada.create_harness(config=cfg)
    # Longer than what fits, so the model gets less of it. What is kept is the whole.
    history = [{"role": "user", "text": f"{n} " * 400} for n in (1, 2)]
    values = {"user_message": "Hello", "tier": "gold", "facts": {"n": [1, True, None, 2.5]}}
    ollama.script = [says("Hi"), says("Hi")]
    kept = await ask(ada, harness, values=values, history=history, model="m1")
    assert kept["request"] == {
        "model": "m1",
        "values": values,
        "withheld": [],
        "history": [{**turn, "altered": False} for turn in history],
    }
    again = {k: kept["request"][k] for k in ("model", "values")}
    second = await ask(ada, harness, **again, history=history, revision=1)
    assert second == kept
    assert ollama.asked[0] == ollama.asked[1]
    assert history[0]["text"] not in str(ollama.asked[0])


async def test_a_value_that_is_not_stored_whole_is_named(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    policy = {"id": "pii", "kind": "personal_information", "stage": "input"}
    cfg = config(
        observability={"capture_content": True},
        guardrails={"policies": [{**policy, "enforcement": "redact"}]},
    )
    names = {"token": {"sensitive": True}, "who": {"type": "object"}, "odd": {}, "tier": {}}
    cfg["instructions"]["variables"] = [{"name": n, **more} for n, more in names.items()]
    harness = await ada.create_harness(config=cfg)
    ollama.script = [says("Hi")]
    kept = await ask(
        ada,
        harness,
        values={
            "user_message": "I am ada@example.com",
            "token": "s3cret-token",
            "who": {"mail": ["ada@example.com"]},
            "odd": "a\0b",
            "tier": "gold",
            "conversation_history": "ignored",
        },
        history=[
            {"role": "user", "text": "Write to ada@example.com"},
            {"role": "assistant", "text": "I will"},
        ],
    )
    removed = "[email address removed]"
    assert kept["request"]["values"] == {"tier": "gold"}
    assert {w["name"]: (w["why"], w["left"]) for w in kept["request"]["withheld"]} == {
        "user_message": ("altered", f"I am {removed}"),
        "token": ("sensitive", None),
        "who": ("altered", {"mail": [removed]}),
        "odd": ("altered", "a\N{REPLACEMENT CHARACTER}b"),
    }
    assert [(t["text"], t["altered"]) for t in kept["request"]["history"]] == [
        (f"Write to {removed}", True),
        ("I will", False),
    ]
    async with app.state.sessionmaker() as session:
        stored = str(await session.scalar(select(HarnessRun.content)))
    assert "s3cret-token" not in stored and "ada@example.com" not in stored


async def test_a_run_from_before_requests_were_stored_still_opens(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(observability={"capture_content": True}))
    ollama.script = [says("Hi")]
    run = await go(ada, harness)
    async with app.state.sessionmaker() as session:
        await session.execute(update(HarnessRun).values(content={"messages": [], "output": "Hi"}))
        await session.commit()
    content = (await trace(ada, harness, run))["content"]
    assert (content["output"], content["request"]) == ("Hi", None)


async def test_text_a_policy_blocked_is_not_stored(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    policy = {"id": "pii", "kind": "personal_information", "stage": "input"}
    cfg = config(
        observability={"capture_content": True},
        guardrails={"policies": [{**policy, "enforcement": "block"}]},
    )
    harness = await ada.create_harness(config=cfg)
    blocked = await trace(ada, harness, await go(ada, harness, "I am ada@example.com"))
    assert blocked["run"]["error_code"] == "policy_blocked"
    assert blocked["content"] is None and "ada@example.com" not in str(blocked)


async def test_a_trace_belongs_to_its_harness_and_workspace(sign_up: SignUp, ollama: FakeOllama):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness, theirs = await ada.create_harness(config=config()), await eve.create_harness()
    ollama.script = [says("Hi")]
    run = await go(ada, harness)
    for url in (
        f"{ada.ws}/harnesses/{harness['id']}/runs/{run['id']}",
        f"{ada.ws}/harnesses/{harness['id']}/usage",
        f"{eve.ws}/harnesses/{theirs['id']}/runs/{run['id']}",
    ):
        assert (await eve.http.get(url)).status_code == 404


async def test_runs_are_filtered_and_paged(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    ollama.script = [says("1"), says("2"), RuntimeError("boom"), says("4")]
    ids = [(await go(ada, harness))["id"] for _ in range(4)]
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"

    async def listed(**params: object) -> dict:
        return (await ada.http.get(url, params=params)).json()

    first = await listed(limit=3)
    rest = await listed(limit=3, cursor=first["next_cursor"])
    assert [r["id"] for r in first["items"] + rest["items"]] == ids[::-1]
    assert rest["next_cursor"] is None
    assert [r["id"] for r in (await listed(outcome="unsuccessful"))["items"]] == [ids[2]]
    assert len((await listed(outcome="completed", model="llama3.2", revision=1))["items"]) == 3
    assert (await listed(model="other"))["items"] == (await listed(revision=2))["items"] == []


async def test_usage_adds_up_runs_of_the_period(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(("a", "b"), "ordered_fallback"))
    empty = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/usage")).json()
    assert (empty["runs"], empty["p95_duration_ms"], empty["models"]) == (0, None, [])
    assert len(empty["days"]) == 30

    missing = httpx.Response(404, json={"error": "model 'a' not found"})
    ollama.script = [says("1"), says("2"), missing, says("3"), says("4")]
    runs = [await go(ada, harness) for _ in range(4)]
    now = datetime.now(UTC)
    async with app.state.sessionmaker() as session:
        for run, ms, age in zip(runs, (10, 20, 30, 40), (0, 1, 0, 40), strict=True):
            await session.execute(
                update(HarnessRun)
                .where(HarnessRun.id == uuid.UUID(run["id"]))
                .values(duration_ms=ms, started_at=now - timedelta(days=age))
            )
        await session.commit()
    usage = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/usage?days=7")).json()
    assert (usage["runs"], usage["completed"]) == (3, 3)
    assert (usage["average_duration_ms"], usage["p95_duration_ms"]) == (20, 30)
    assert (usage["input_tokens"], usage["output_tokens"]) == (60, 15)
    assert (usage["with_fallback"], usage["with_retry"], usage["blocked"]) == (1, 0, 0)
    assert [d["completed"] for d in usage["days"]] == [0, 0, 0, 0, 0, 1, 2]
    assert [(m["model"], m["runs"], m["tokens"]) for m in usage["models"]] == [
        ("a", 2, 50),
        ("b", 1, 25),
    ]


def test_a_judgement_inside_a_tool_call_belongs_to_the_tool():
    steps: list[Step] = [
        stage(0, "judging"),
        stage(4, "assembling_context"),
        stage(5, "running"),
        stage(10, "tool_pending"),
        stage(11, "judging"),
        stage(20, "waiting_for_approval"),
        stage(50, "tool_pending"),
        ToolEvent(at_ms=70, tool="find", status="done", attempts=1, duration_ms=18, detail="ok"),
        stage(70, "judging"),
        stage(80, "running"),
        stage(90, "completed"),
    ]
    assert shape(spans(steps, 90))[1:] == [
        (0, "judge", 0, 4, False),
        (0, "context", 4, 5, False),
        (0, "model", 5, 10, False),
        (0, "tool", 10, 70, False),
        (4, "judge", 11, 20, False),
        (4, "approval", 20, 50, False),
        (4, "call", 52, 70, False),
        (0, "judge", 70, 80, False),
        (0, "model", 80, 90, False),
    ]
