"""Choosing the model that took the least time before."""

import json
import uuid

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_cheapest import HAIKU, LOCAL, LUNA, OPUS, OWN, codes, parsed
from tests.test_evaluations import add, case, evaluate
from tests.test_runs import SCHEMA, FakeOllama, config, ndjson, ollama, says
from tests.test_runs import run as run_once
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.domain.cost import Pace, fastest
from tyrantera.harness.domain.validation import draft_budget
from tyrantera.harness.runtime.prepare import candidates, reachable
from tyrantera.harness.runtime.speed import FAILING_SECONDS, FRESH_SECONDS, MOST_EACH, Speeds

__all__ = ["ollama"]

HERE, THERE = uuid.uuid4(), uuid.uuid4()


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def three(*bindings: dict, **modules) -> HarnessConfig:
    cfg = parsed(*(bindings or (LUNA, LOCAL, OWN)), **modules).canonical()
    cfg["models"]["strategy"] = "fastest"
    return HarnessConfig.model_validate(cfg)


def order(paces: dict[str, Pace], tokens: int = 100) -> list[str]:
    return [b.id for b in fastest(three(), tokens, paces)[0]]


def took(*seconds: float, failing: bool = False) -> Pace:
    return Pace(seconds, failing)


def test_the_lowest_median_comes_first_and_the_reason_has_every_figure():
    # One slow answer, as when a model has to be loaded, does not decide.
    paces = {"gpt-6-luna": took(2, 2, 2), "llama3-2": took(1, 30, 1.5), "mixtral": took(3, 3, 3, 4)}
    chosen, reason = fastest(three(), 100, paces)
    assert [b.id for b in chosen] == ["llama3-2", "gpt-6-luna", "mixtral"]
    assert reason == (
        "the fastest that fits. In order: "
        "llama3-2 (llama3.2) at 1.50 seconds, the median of 3 measurements; "
        "gpt-6-luna (gpt-6-luna) at 2.00 seconds, the median of 3 measurements; "
        "mixtral (mixtral) at 3.00 seconds, the median of 4 measurements"
    )


def test_equal_times_keep_the_order_listed():
    assert order({b: took(1, 1, 1) for b in ("mixtral", "llama3-2", "gpt-6-luna")}) == [
        "gpt-6-luna",
        "llama3-2",
        "mixtral",
    ]


def test_a_model_without_enough_measurements_gets_a_turn_first():
    assert order({}) == ["gpt-6-luna", "llama3-2", "mixtral"]
    chosen, reason = fastest(three(), 100, {"llama3-2": took(1, 1, 1), "mixtral": took(0.1, 0.1)})
    # If it fails, a model that is known to be fast is tried before another unknown one.
    assert [b.id for b in chosen] == ["gpt-6-luna", "llama3-2", "mixtral"]
    assert reason.startswith("not measured often enough yet, so it goes first. In order: ")
    assert "gpt-6-luna (gpt-6-luna), measured 0 of the 3 times needed" in reason
    assert "mixtral (mixtral), measured 2 of the 3 times needed" in reason


def test_a_model_that_just_failed_comes_last():
    paces = {"gpt-6-luna": took(failing=True), "llama3-2": took(1, 1, 1, failing=True)}
    paces["mixtral"] = took(9, 9, 9)
    chosen, reason = fastest(three(), 100, paces)
    assert [b.id for b in chosen] == ["mixtral", "gpt-6-luna", "llama3-2"]
    assert reason.count("last because it failed a moment ago") == 2
    paces["mixtral"] = took(failing=True)
    assert fastest(three(), 100, paces)[1].startswith("all that fit failed a moment ago")


def test_a_model_that_is_too_small_is_left_out():
    config = three(HAIKU, OPUS, limits={"max_input_tokens": 500_000})
    paces = {"claude-haiku-4-5": took(1, 1, 1), "claude-opus-5-5": took(5, 5, 5)}
    chosen, reason = candidates(config, {}, 300_000, paces=paces)
    assert [b.id for b in chosen] == ["claude-opus-5-5"]
    assert ". Left out: claude-haiku-4-5 (claude-haiku-4-5), which may get 195,904" in reason


def test_it_is_sized_and_priced_like_the_cheapest():
    for models in ((HAIKU, OPUS), (LUNA, OWN), (LOCAL, LUNA)):
        assert draft_budget(three(*models)) == draft_budget(parsed(*models))
    assert [i for i, _ in reachable(three())] == [0, 1, 2]
    assert [i for i, _ in reachable(three(), only="mixtral")] == [2]


def test_what_cannot_work_is_said():
    assert codes(three(LUNA)) == {("models.bindings", "no_choice")}
    # A price has no part in it.
    assert codes(three(LUNA, OWN)) == set()


def test_measurements_get_old_and_only_the_last_ones_count():
    clock = Clock()
    speeds, config = Speeds(clock=clock), three()
    add = speeds.timer(HERE, config)
    assert add
    [luna, *_] = config.models.bindings
    add(luna, 50)
    clock.now += FRESH_SECONDS / 2
    for _ in range(3):
        add(luna, 2)
    assert speeds.paces(HERE, config)["gpt-6-luna"].seconds == (50, 2, 2, 2)
    clock.now += FRESH_SECONDS / 2
    assert speeds.paces(HERE, config)["gpt-6-luna"].seconds == (2, 2, 2)
    for _ in range(MOST_EACH + 5):
        add(luna, 3)
    assert speeds.paces(HERE, config)["gpt-6-luna"].seconds == (3,) * MOST_EACH


def test_a_failure_counts_for_a_while_or_until_the_next_answer():
    clock = Clock()
    speeds, config = Speeds(clock=clock), three()
    add = speeds.timer(HERE, config)
    assert add
    [luna, *_] = config.models.bindings
    add(luna, None)
    assert speeds.paces(HERE, config)["gpt-6-luna"] == Pace((), True)
    clock.now += FAILING_SECONDS
    assert speeds.paces(HERE, config)["gpt-6-luna"] == Pace((), False)
    add(luna, None)
    add(luna, 1)
    assert speeds.paces(HERE, config)["gpt-6-luna"] == Pace((1,), False)


def test_only_the_same_configuration_of_the_same_workspace_shares_measurements():
    speeds, config = Speeds(most=2), three()
    add = speeds.timer(HERE, config)
    assert add
    add(config.models.bindings[0], 1)
    assert speeds.paces(HERE, HarnessConfig.model_validate(config.canonical()))
    assert not speeds.paces(THERE, config)
    changed = config.model_copy(deep=True)
    changed.instructions.system = "Write a very long answer."
    assert not speeds.paces(HERE, changed)
    # Never more than `most` configurations, and those of other strategies take no room.
    assert speeds.timer(HERE, parsed(LUNA)) is None
    for workspace in (THERE, uuid.uuid4()):
        more = speeds.timer(workspace, config)
        assert more
        more(config.models.bindings[0], 1)
    assert len(speeds._records) == 2
    assert not speeds.paces(HERE, config)


def saved(app: FastAPI, api: Api, harness: dict) -> dict[str, Pace]:
    config = HarnessConfig.model_validate(harness["config"])
    return app.state.runner.speeds.paces(uuid.UUID(api.workspace_id), config)


async def again(api: Api, harness: dict, **body) -> dict:
    body.setdefault("values", {"user_message": "Hello"})
    response = await api.http.post(f"{api.ws}/harnesses/{harness['id']}/runs", json=body)
    assert response.status_code == 200, response.text
    return json.loads(response.text.splitlines()[-1])


def routing(run: dict) -> str:
    [step] = [s for s in run["steps"] if s.get("state") == "routing"]
    return step["detail"]


async def test_models_are_measured_and_then_the_fastest_answers(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(("a", "b"), "fastest"))
    ollama.script = [says("Yes")] * 6
    for _ in range(5):
        await again(ada, harness)
    # A person picked the model of this one, which measures it as well.
    result = await again(ada, harness, model="m1")
    assert routing(result["run"]).startswith("b: picked by the person")
    assert [a["model"] for a in ollama.asked] == ["a"] * 3 + ["b"] * 3
    known = saved(app, ada, harness)
    assert [len(known[m].seconds) for m in ("m0", "m1")] == [3, 3]
    # The stand-in is equally fast for both, so the times are set here.
    add = app.state.runner.speeds.timer(
        uuid.UUID(ada.workspace_id), HarnessConfig.model_validate(harness["config"])
    )
    [a, b] = HarnessConfig.model_validate(harness["config"]).models.bindings
    for _ in range(MOST_EACH):
        add(a, 5)
        add(b, 2)
    ollama.script = [says("Yes")]
    result = await again(ada, harness)
    assert result["run"]["model"] == "b"
    assert routing(result["run"]) == (
        "b: the fastest that fits. In order: m1 (b) at 2.00 seconds, the median of 20 "
        "measurements; m0 (a) at 5.00 seconds, the median of 20 measurements."
    )


async def test_a_failure_moves_to_the_next_and_is_remembered(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(("a", "b"), "fastest"))
    ollama.script = [ndjson({"error": "gone"}, status=404), says("Yes"), says("Yes")]
    result = await again(ada, harness)
    assert (result["output"], result["run"]["model"]) == ("Yes", "b")
    assert [s["then"] for s in result["run"]["steps"] if s["type"] == "failure"] == ["fallback"]
    # What took over is not measured, as it can find part of the work done.
    assert saved(app, ada, harness) == {"m0": Pace((), True)}
    result = await again(ada, harness)
    assert "m0 (a), measured 0 of the 3 times needed, last because it failed" in routing(
        result["run"]
    )
    assert [a["model"] for a in ollama.asked] == ["a", "b", "b"]


@pytest.mark.parametrize("on_invalid", ["fail", "fallback_model"])
async def test_an_answer_that_is_refused_is_a_failure(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama, on_invalid: str
):
    ada = await sign_up("Ada")
    output = {"format": "json", "json_schema": SCHEMA, "on_invalid": on_invalid}
    harness = await ada.create_harness(config=config(("a", "b"), "fastest", output=output))
    ollama.script = [says("no"), says('{"answer": "yes"}')]
    await again(ada, harness)
    assert saved(app, ada, harness) == {"m0": Pace((), True)}


async def test_a_model_that_takes_all_the_time_there_is_has_failed(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    limits = {"max_wall_clock_seconds": 0.2}
    reliability = {"initial_backoff_ms": 60_000, "max_backoff_ms": 60_000}
    cfg = config(("a", "b"), "fastest", limits=limits) | {"reliability": reliability}
    harness = await ada.create_harness(config=cfg)
    ollama.script = [httpx.ConnectError("down")]
    assert (await again(ada, harness))["run"]["status"] == "timed_out"
    assert saved(app, ada, harness) == {"m0": Pace((), True)}


async def test_test_cases_measure_too(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(("a", "b"), "fastest"))
    await add(ada, harness, *(case(f"Case {n}") for n in range(5)))
    ollama.script = [says("Hello Ada")] * 5
    report = await evaluate(ada, harness)
    assert [r["model"] for r in report["results"]] == ["a", "a", "a", "b", "b"]
    known = saved(app, ada, harness)
    assert [len(known[m].seconds) for m in ("m0", "m1")] == [3, 2]


async def test_other_strategies_measure_nothing(app: FastAPI, sign_up: SignUp, ollama: FakeOllama):
    before = dict(app.state.runner.speeds._records)
    ollama.script = [says("Yes")]
    await run_once(await sign_up("Ada"), config(("a", "b"), "ordered_fallback"))
    assert app.state.runner.speeds._records == before
