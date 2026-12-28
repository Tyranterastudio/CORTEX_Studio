"""Test cases whose answers a model scores."""

import json
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from sqlalchemy import select, update

from tests.conftest import SignUp
from tests.test_evaluations import add, case, evaluate, seen, start
from tests.test_runs import FakeOllama, config, ollama, says
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.domain.evaluation import CaseContent, judge
from tyrantera.harness.domain.validation import validate
from tyrantera.harness.models import Evaluation, EvaluationResult
from tyrantera.harness.runtime.judge import ASSESSMENT
from tyrantera.harness.runtime.prepare import reachable, run_blockers

__all__ = ["ollama"]

POLITE = {"kind": "judged", "criterion": "It is polite."}
SHORT = {"kind": "judged", "criterion": "It is short."}


def scoring(judge_model: str = "scorer", **modules) -> dict:
    modules = {"evaluation": {"judge": "m1"}, **modules}
    return config(models=("llama3.2", judge_model), **modules)


def score(holds: bool, reason: str = "It says zebra.") -> httpx.Response:
    return says(json.dumps({"reason": reason, "holds": holds}))


def judged(done: dict, index: int = 0) -> dict:
    return done["results"][index]["checks"][1]


async def test_a_model_scores_the_answer(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=scoring())
    await add(ada, harness, case(checks=[POLITE, SHORT, POLITE]))
    ollama.script = [says("Good day"), score(True), score(False)]
    done = await evaluate(ada, harness)

    [result] = done["results"]
    assert result["status"] == "failed"
    assert [c["passed"] for c in result["checks"]] == [True, True, False, True]
    assert judged(done)["detail"] == 'scorer judged that this holds: "It is polite."'
    assert judged(done)["judgement"] | {"input_tokens": 0, "output_tokens": 0} == {
        "model": "scorer",
        "holds": True,
        "reason": "It says zebra.",
        "problem": "",
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0.0,
    }
    # The same criterion twice is asked once, and another model than the one that answered is asked.
    answer, polite, short = ollama.asked
    assert [a["model"] for a in ollama.asked] == ["llama3.2", "scorer", "scorer"]
    assert "format" not in answer or answer["format"] is None
    assert polite["format"] == ASSESSMENT
    assert "It is polite." in polite["messages"][0]["content"]
    assert "It is short." in short["messages"][0]["content"]
    data = json.loads(polite["messages"][-1]["content"])
    assert (data["user_message"], data["response"]) == ("Hello", "Good day")
    # Scoring is not part of what the case took or used.
    assert result["model"] == "llama3.2"
    assert "zebra" not in json.dumps(result["steps"])
    assert not [s for s in result["steps"] if s.get("state") == "judging"]


async def test_without_a_verdict_the_check_fails(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    cfg = scoring(reliability={"max_attempts": 1})
    harness = await ada.create_harness(config=cfg)
    await add(ada, harness, *(case(name, checks=[POLITE]) for name in ("Prose", "Down", "Broken")))
    ollama.script = [
        *(says("Hi"), says("Yes, very polite!")),
        *(says("Hi"), httpx.ConnectError("no")),
        *(says("Hi"), RuntimeError("a bug")),
    ]
    done = await evaluate(ada, harness)
    assert [r["status"] for r in done["results"]] == ["failed"] * 3
    prose, down = judged(done, 0), judged(done, 1)
    assert "gave no verdict" in prose["detail"]
    assert "not a verdict" in prose["judgement"]["problem"]
    assert "failed on the server" in judged(done, 2)["detail"]
    assert (down["judgement"]["holds"], bool(down["judgement"]["problem"])) == (None, True)


async def test_a_failed_run_is_not_scored(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=scoring(reliability={"max_attempts": 1}))
    await add(ada, harness, case(checks=[POLITE]))
    ollama.script = [httpx.ConnectError("no")]
    done = await evaluate(ada, harness)
    assert (judged(done)["passed"], judged(done)["judgement"]) == (False, None)
    assert len(ollama.asked) == 1


async def test_a_judge_sees_only_what_the_policies_let_through(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    policy = {
        "id": "pii",
        "kind": "personal_information",
        "stage": "input",
        "enforcement": "redact",
    }
    harness = await ada.create_harness(config=scoring(guardrails={"policies": [policy]}))
    await add(ada, harness, case(message="I am ada@example.com", checks=[POLITE]))
    ollama.script = [says("Hi"), score(True)]
    assert (await evaluate(ada, harness))["results"][0]["status"] == "passed"
    assert "ada@example.com" not in json.dumps(ollama.asked)


async def test_scoring_needs_a_model_only_when_a_case_asks(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, case())
    ollama.script = [says("Hi")]
    assert (await evaluate(ada, harness))["status"] == "completed"
    await add(ada, harness, case(checks=[POLITE]))
    assert (await start(ada, harness)).json()["error"]["code"] == "no_judge"


async def test_a_scoring_model_needs_its_key(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    cfg = scoring()
    cfg["models"]["bindings"][1] |= {"provider": "openai", "model": "gpt-x"}
    parsed = HarnessConfig.model_validate(cfg)
    # A run never calls it, so only an evaluation that scores is held up.
    assert ([i for i, _ in reachable(parsed)], run_blockers(parsed)) == ([0], [])
    harness = await ada.create_harness(config=cfg)
    await add(ada, harness, case(checks=[POLITE]))
    error = (await start(ada, harness)).json()["error"]
    assert (error["code"], error["details"][0]["code"]) == ("not_runnable", "credential_missing")


async def test_another_judge_is_not_compared(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=scoring())
    await add(ada, harness, case("Judged", checks=[POLITE]), case("Plain"))
    script = [says("Hi"), score(True), says("Hi")]
    ollama.script = [*script]
    first = await evaluate(ada, harness)
    ollama.script = [says("Hi"), score(False), says("Hi")]
    same = await evaluate(ada, harness, baseline=first["id"])
    assert [r["change"] for r in same["results"]] == ["regressed", "same"]

    await ada.save(harness, scoring("other"))
    ollama.script = [says("Hi"), score(False), says("Hi")]
    other = await evaluate(ada, harness, baseline=first["id"])
    assert [r["change"] for r in other["results"]] == ["not_comparable", "same"]


async def test_reasons_are_forgotten_with_the_response(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=scoring())
    await add(ada, harness, case(checks=[POLITE, {"kind": "contains", "text": "old"}]))
    ollama.script = [says("Old"), score(True), says("New"), score(True)]
    await evaluate(ada, harness)
    async with app.state.sessionmaker() as session:
        await session.execute(
            update(Evaluation).values(started_at=datetime.now(UTC) - timedelta(days=31))
        )
        await session.commit()
    await evaluate(ada, harness)
    async with app.state.sessionmaker() as session:
        rows = await session.scalars(select(EvaluationResult))
        checks = {row.output: row.checks for row in rows}
    old, new = checks[None], checks["New"]
    assert [c["kind"] for c in old] == ["answered", "judged", "contains"]
    assert (old[1]["judgement"]["reason"], old[1]["passed"]) == (None, True)
    assert new[1]["judgement"]["reason"] == "It says zebra."


def test_a_check_nobody_judged_does_not_pass():
    judged_case = CaseContent(name="a", checks=[POLITE])
    assert not judge(judged_case, seen())[1].passed


def test_the_scoring_model_has_to_exist_and_counts_as_used():
    def codes(judge_id: str) -> list[str]:
        cfg = scoring(evaluation={"judge": judge_id})
        return [i.code for i in validate(HarnessConfig.model_validate(cfg))]

    assert "unknown_model" in codes("gone")
    assert not {"unknown_model", "binding_unused"} & set(codes("m1"))
