"""When a model that keeps failing is left alone, and when it is called again."""

import asyncio
import uuid

import httpx
import pytest
from fastapi import FastAPI
from pydantic import TypeAdapter

from tests.conftest import SignUp
from tests.test_evaluations import add, case, evaluate
from tests.test_model_apis import SAYS, api_server, refuses, with_key
from tests.test_model_apis import binding as hosted
from tests.test_model_apis import config as hosted_config
from tests.test_runs import FakeOllama, Silent, config, ndjson, ollama, run, says
from tyrantera.harness.domain.config import ModelBinding
from tyrantera.harness.runtime.circuit import Circuits
from tyrantera.harness.runtime.engine import Step
from tyrantera.harness.runtime.provider import FailureKind, ProviderError
from tyrantera.harness.runtime.trace import spans

__all__ = ["api_server", "ollama"]

HERE, THERE = uuid.uuid4(), uuid.uuid4()
DOWN = httpx.ConnectError("down")


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def circuits(clock: Clock) -> Circuits:
    return Circuits(3, 30, clock=clock)


def model(name: str = "m", **changed) -> ModelBinding:
    return ModelBinding.model_validate(
        {"id": "a", "provider": "openai", "model": name, "credential": "key", **changed}
    )


def call(
    circuits: Circuits,
    failure: BaseException | None = None,
    *,
    workspace: uuid.UUID = HERE,
    binding: ModelBinding | None = None,
    timeout: float = 60,
) -> str:
    """One call that ends this way. Returns what came of it."""
    try:
        with circuits.call(workspace, binding or model(), timeout):
            if failure:
                raise failure
    except ProviderError as error:
        return error.kind
    except asyncio.CancelledError:
        return "cancelled"
    return "answered"


def fails(kind: FailureKind = FailureKind.network, **extra) -> ProviderError:
    return ProviderError(kind, "It broke.", **extra)


def open_up(circuits: Circuits, **where) -> None:
    for _ in range(3):
        assert call(circuits, fails(), **where) == "network"
    assert call(circuits, **where) == "circuit_open"


def test_it_opens_after_failures_in_a_row_and_a_trial_closes_it(circuits: Circuits, clock: Clock):
    open_up(circuits)
    clock.now += 29.9
    assert call(circuits) == "circuit_open"
    clock.now += 0.1
    assert call(circuits) == "answered"
    # Closed again, and counting from nothing.
    assert [call(circuits, fails()) for _ in range(2)] == ["network"] * 2
    assert call(circuits) == "answered"


def test_a_failed_trial_opens_it_for_the_whole_time_again(circuits: Circuits, clock: Clock):
    open_up(circuits)
    clock.now += 45
    assert call(circuits, fails()) == "network"
    clock.now += 29
    assert call(circuits) == "circuit_open"
    clock.now += 1
    assert call(circuits) == "answered"
    assert not circuits._circuits


def test_an_answer_in_between_starts_the_count_again(circuits: Circuits):
    for _ in range(4):
        assert [call(circuits, fails()) for _ in range(2)] == ["network"] * 2
        assert call(circuits) == "answered"


@pytest.mark.parametrize(
    ("kind", "extra", "counts"),
    [
        (FailureKind.network, {}, True),
        (FailureKind.provider_timeout, {}, True),
        (FailureKind.provider_unavailable, {}, True),
        (FailureKind.provider_timeout, {"answered": True}, False),
        (FailureKind.provider_unavailable, {"answered": True}, False),
        (FailureKind.rate_limited, {}, False),
        (FailureKind.key_not_usable, {}, False),
        (FailureKind.request_refused, {}, False),
        (FailureKind.model_missing, {}, False),
        (FailureKind.context_overflow, {}, False),
        (FailureKind.declined, {}, False),
        (FailureKind.output_limit, {}, False),
    ],
)
def test_only_an_unwell_provider_counts(
    circuits: Circuits, kind: FailureKind, extra: dict, counts: bool
):
    for _ in range(3):
        assert call(circuits, fails(kind, **extra)) == kind
    assert call(circuits) == ("circuit_open" if counts else "answered")


def test_other_ends_neither_count_nor_set_the_count_back(circuits: Circuits):
    others = [fails(FailureKind.rate_limited), asyncio.CancelledError(), RuntimeError("a defect")]
    for other in others:
        call(circuits, fails())
        try:
            call(circuits, other)
        except RuntimeError:
            assert other is others[-1]
    assert call(circuits) == "circuit_open"


@pytest.mark.parametrize("end", [fails(FailureKind.rate_limited), asyncio.CancelledError()])
def test_a_trial_that_says_nothing_leaves_the_next_call_to_try(
    circuits: Circuits, clock: Clock, end: BaseException
):
    open_up(circuits)
    clock.now += 30
    assert call(circuits, end) != "circuit_open"
    assert call(circuits) == "answered"


def test_what_a_failure_says_when_it_opens(circuits: Circuits, clock: Clock):
    call(circuits, fails())
    call(circuits, fails())
    with pytest.raises(ProviderError) as last, circuits.call(HERE, model(), 60):
        raise fails()
    assert last.value.message == (
        "It broke. m has failed several times in a row, so it is not called again for 30 seconds."
    )
    assert not last.value.retryable(["network"])  # type: ignore[list-item]
    clock.now += 29.5
    with pytest.raises(ProviderError, match=r"again in 1 second\."):
        circuits.call(HERE, model(), 60).__enter__()


async def test_only_one_call_at_a_time_is_the_trial(circuits: Circuits, clock: Clock):
    open_up(circuits)
    clock.now += 30
    answer = asyncio.Event()
    reached = 0

    async def ask() -> str:
        nonlocal reached
        try:
            with circuits.call(HERE, model(), 60):
                reached += 1
                await answer.wait()
        except ProviderError as error:
            assert "Another call is trying it now" in error.message
            return error.kind
        return "answered"

    calls = [asyncio.create_task(ask()) for _ in range(20)]
    done, waiting = await asyncio.wait(calls, return_when=asyncio.FIRST_COMPLETED)
    assert (reached, len(done), len(waiting)) == (1, 19, 1)
    assert {task.result() for task in done} == {"circuit_open"}
    answer.set()
    assert await waiting.pop() == "answered"
    assert await asyncio.gather(ask(), ask()) == ["answered"] * 2


@pytest.mark.parametrize("works", [True, False])
def test_a_call_from_before_it_opened_changes_nothing(
    circuits: Circuits, clock: Clock, works: bool
):
    early = circuits.call(HERE, model(), 60)
    early.__enter__()
    open_up(circuits)
    clock.now += 20
    if works:
        early.__exit__(None, None, None)
    else:
        error = fails()
        with pytest.raises(ProviderError, match="not called again for 10 seconds"):
            early.__exit__(ProviderError, error, None)
    assert call(circuits) == "circuit_open"
    clock.now += 10
    assert call(circuits) == "answered"


@pytest.mark.parametrize(
    "other",
    [
        {"workspace": THERE},
        {"binding": model("other")},
        {"binding": model(credential="other")},
        {"binding": model(provider="azure", base_url="https://a.example.com")},
        {"timeout": 5},
    ],
)
def test_what_else_is_called_is_not_affected(circuits: Circuits, other: dict):
    open_up(circuits)
    assert call(circuits, **other) == "answered"


def test_two_addresses_have_two_circuits(circuits: Circuits):
    a, b = (
        model(provider="self_hosted", base_url=f"https://{name}.example.com/v1") for name in "ab"
    )
    open_up(circuits, binding=a)
    assert call(circuits, binding=b) == "answered"


def test_memory_is_bounded(clock: Clock):
    circuits = Circuits(1, 30, clock=clock, most=100)
    for n in range(1_000):
        call(circuits, fails(), binding=model(f"m{n}"))
    assert len(circuits._circuits) == 100
    # What was forgotten is simply called again.
    assert call(circuits, binding=model("m0")) == "answered"
    assert call(circuits, binding=model("m999")) == "circuit_open"


# In a run


@pytest.fixture
def running(app: FastAPI, monkeypatch: pytest.MonkeyPatch, circuits: Circuits) -> Circuits:
    monkeypatch.setattr(app.state.runner, "_circuits", circuits)
    return circuits


def failures(result: dict) -> list[tuple[str, str, str]]:
    return [
        (s["model"], s["kind"], s["then"]) for s in result["run"]["steps"] if s["type"] == "failure"
    ]


async def test_a_run_falls_back_at_once_and_says_so(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits, clock: Clock
):
    ada = await sign_up("Ada")
    cfg = config(("a", "b"), "ordered_fallback", reliability={"max_attempts": 10})
    cfg["reliability"] |= {"initial_backoff_ms": 0, "max_backoff_ms": 0}
    ollama.script = [DOWN, DOWN, DOWN, says("From b"), says("From b again"), says("a is back")]
    _, first = await run(ada, cfg)
    # The third failure opens it, so the other seven attempts are not made.
    assert failures(first) == [("a", "network", "retry")] * 2 + [("a", "network", "fallback")]

    _, second = await run(ada, cfg)
    assert second["output"] == "From b again"
    assert failures(second) == [("a", "circuit_open", "fallback")]
    assert second["run"]["model_calls"] == 1
    steps = TypeAdapter(list[Step]).validate_python(second["run"]["steps"])
    found = spans(steps, second["run"]["duration_ms"])
    assert [(s.kind, s.failed) for s in found[1:]] == [
        ("context", False),
        ("routing", False),
        ("model", True),
        ("model", False),
    ]
    assert found[3].detail.startswith("a was not called, because it failed several times")

    clock.now += 30
    _, third = await run(ada, cfg)
    assert (third["output"], failures(third)) == ("a is back", [])


async def test_a_run_without_another_model_fails_with_its_own_code(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits
):
    ada = await sign_up("Ada")
    ollama.script = [DOWN] * 3
    await run(ada, config())
    _, result = await run(ada, config())
    assert (result["run"]["status"], result["run"]["error_code"]) == ("failed", "circuit_open")
    assert (result["run"]["model"], result["run"]["model_calls"]) == (None, 0)
    assert len(ollama.asked) == 3


async def test_one_workspace_does_not_stop_another(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits
):
    ollama.script = [DOWN] * 3 + [says("Yes")]
    await run(await sign_up("Ada"), config())
    _, result = await run(await sign_up("Eve"), config())
    assert result["output"] == "Yes"


async def test_a_harness_can_do_without(sign_up: SignUp, ollama: FakeOllama, running: Circuits):
    cfg = config(reliability={"max_attempts": 5, "circuit_breaker": False})
    cfg["reliability"] |= {"initial_backoff_ms": 0, "max_backoff_ms": 0}
    ollama.script = [DOWN] * 4 + [says("Yes")]
    _, result = await run(await sign_up("Ada"), cfg)
    assert (result["output"], result["run"]["model_calls"]) == ("Yes", 5)


@pytest.mark.parametrize("status", [401, 429, 400])
async def test_a_bad_key_or_limit_never_opens_it(
    sign_up: SignUp, api_server, running: Circuits, status: int
):
    ada = await with_key(sign_up, "openai")
    cfg = hosted_config(hosted("openai"), reliability={"max_attempts": 1})
    error = {"code": None, "message": "No."}
    api_server.script = [refuses(status, error) for _ in range(4)] + [SAYS["openai"]("Yes")]
    for _ in range(4):
        _, result = await run(ada, cfg)
        assert failures(result)[0][1] != "circuit_open"
    assert (await run(ada, cfg))[1]["output"] == "Yes"


async def test_a_silent_model_counts_and_a_slow_one_does_not(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits
):
    class Slow(Silent):
        async def __aiter__(self):
            yield b'{"message": {"content": "Once"}, "done": false}\n'
            await asyncio.sleep(60)

    ada = await sign_up("Ada")
    cfg = config(reliability={"attempt_timeout_seconds": 0.2, "max_attempts": 1})
    for stream, last in ((Slow, "provider_timeout"), (Silent, "circuit_open")):
        ollama.script = [httpx.Response(200, stream=stream()) for _ in range(4)]
        ends = [(await run(ada, cfg))[1]["run"]["error_code"] for _ in range(4)]
        assert ends == ["provider_timeout"] * 3 + [last]


async def test_a_judge_that_is_left_alone_counts_as_no_verdict(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits
):
    ada = await sign_up("Ada")
    policy = {"id": "steer", "kind": "prompt_injection", "stage": "input"}
    cfg = config(("a", "judge"), guardrails={"judge": "m1", "policies": [policy]})
    ollama.script = [DOWN] * 3
    await run(ada, cfg)
    _, result = await run(ada, cfg)
    assert result["run"]["error_code"] == "policy_blocked"
    [decision] = [s for s in result["run"]["steps"] if s["type"] == "policy"]
    assert "judge was not called, because it failed several times" in decision["detail"]
    assert len(ollama.asked) == 3


async def test_an_evaluation_asks_for_every_case(
    sign_up: SignUp, ollama: FakeOllama, running: Circuits
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(reliability={"max_attempts": 1}))
    await add(ada, harness, *[case()] * 5)
    broken = ndjson({"error": "out of memory"}, status=500)
    ollama.script = [broken] * 4 + [says("Yes")]
    done = await evaluate(ada, harness)
    assert [r["status"] for r in done["results"]] == ["failed"] * 4 + ["passed"]
    assert len(ollama.asked) == 5
    # Nor does it stop the runs of people.
    ollama.script = [says("Hello")]
    assert (await run(ada, config()))[1]["output"] == "Hello"
