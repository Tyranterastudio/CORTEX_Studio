"""Choosing the cheapest model that a request fits."""

from datetime import date

import pytest

from tests.conftest import SignUp
from tests.test_model_apis import SAYS, api_server, refuses, with_key
from tests.test_runs import SHOW, FakeOllama, ollama, run, says
from tyrantera.harness.domain.budget import call_cost
from tyrantera.harness.domain.config import HarnessConfig, load_config
from tyrantera.harness.domain.cost import cheapest
from tyrantera.harness.domain.validation import draft_budget, validate
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare, reachable

__all__ = ["api_server", "ollama"]

TODAY = date(2026, 12, 28)


def binding(model: str, provider: str = "openai", **extra) -> dict:
    return {"id": model.replace(".", "-"), "provider": provider, "model": model, **extra}


ASTRA, SOL, LUNA = binding("gpt-6-astra"), binding("gpt-6-sol"), binding("gpt-6-luna")
HAIKU = binding("claude-haiku-4-5", "anthropic")  # Holds 200,000 tokens.
OPUS = binding("claude-opus-5-5", "anthropic")
LOCAL = binding("llama3.2", "ollama")
OWN = binding("mixtral", "self_hosted", base_url="https://models.example.com/v1")


def parsed(*bindings: dict, **modules) -> HarnessConfig:
    return HarnessConfig.model_validate(
        {
            "instructions": {"system": "Be kind."},
            "models": {"strategy": "cheapest", "bindings": list(bindings)},
            **modules,
        }
    )


def order(config: HarnessConfig, tokens: int = 1_000, on: date = TODAY) -> list[str]:
    return [b.model for b in cheapest(config, tokens, on=on)[0]]


def test_the_lowest_estimate_comes_first_and_the_reason_shows_them_all():
    config = parsed(ASTRA, LUNA, SOL)
    chosen, reason = cheapest(config, 1_000, on=TODAY)
    assert [b.model for b in chosen] == ["gpt-6-luna", "gpt-6-sol", "gpt-6-astra"]
    # 1,000 tokens in and at most 4,096 out, at list prices.
    assert reason == (
        "the cheapest that fits. In order: gpt-6-luna (gpt-6-luna) at up to $0.002148; "
        "gpt-6-sol (gpt-6-sol) at up to $0.042960; gpt-6-astra (gpt-6-astra) at up to $0.214800"
    )
    assert cheapest(config, 1_000, on=TODAY) == (chosen, reason)


def test_the_output_a_model_may_write_is_part_of_its_cost():
    short = {**SOL, "parameters": {"max_output_tokens": 10}}
    assert order(parsed(LUNA, short), tokens=10_000) == ["gpt-6-luna", "gpt-6-sol"]
    assert order(parsed(LUNA, short), tokens=10) == ["gpt-6-sol", "gpt-6-luna"]


def test_equal_costs_keep_the_order_listed():
    twins = (
        binding("gemini-3.8-flash", "google_gemini"),
        binding("gemini-3.6-flash", "google_gemini"),
    )
    assert order(parsed(*twins)) == ["gemini-3.8-flash", "gemini-3.6-flash"]
    assert order(parsed(*reversed(twins))) == ["gemini-3.6-flash", "gemini-3.8-flash"]


def test_the_price_of_the_day_counts():
    # Its half price ends with the year.
    flash = binding("gemini-3.6-flash", "google_gemini")
    config = parsed(binding("gpt-6.1-terra"), flash, limits={"max_output_tokens": 1})
    assert order(config, 1_000)[0] == "gemini-3.6-flash"
    assert order(config, 1_000, date(2027, 1, 1))[0] == "gpt-6.1-terra"


def test_an_unknown_price_is_never_taken_as_low():
    chosen, reason = cheapest(parsed(OWN, ASTRA, LUNA), 1_000, on=TODAY)
    assert [b.model for b in chosen] == ["gpt-6-luna", "gpt-6-astra", "mixtral"]
    assert reason.endswith("mixtral (mixtral), whose price is not known")
    _, reason = cheapest(parsed(OWN), 1_000, on=TODAY)
    assert reason.startswith("no price is known, so the first that fits.")


def test_a_local_model_costs_nothing_and_the_reason_says_why():
    chosen, reason = cheapest(parsed(LUNA, LOCAL), 1_000, on=TODAY)
    assert chosen[0].model == "llama3.2"
    assert "llama3-2 (llama3.2) at $0, as it runs on your own machine" in reason


def test_a_model_that_is_too_small_is_left_out():
    config = parsed(HAIKU, OPUS, limits={"max_input_tokens": 500_000})
    assert order(config) == ["claude-haiku-4-5", "claude-opus-5-5"]
    chosen, reason = cheapest(config, 300_000, on=TODAY)
    assert [b.model for b in chosen] == ["claude-opus-5-5"]
    # Its tokens are longer, so it needs fewer of them for the same text.
    assert reason.endswith(
        ". Left out: claude-haiku-4-5 (claude-haiku-4-5), which may get 195,904 input tokens and "
        "needs 230,770"
    )


def test_each_model_is_priced_in_its_own_tokens():
    config = parsed(binding("claude-haiku-5-5", "anthropic"), LUNA)
    assert len({call_cost(b, 1_000, 1, on=TODAY) for b in config.models.bindings}) == 1
    # Their rates are the same, but Claude counts more tokens in the same text.
    assert order(config) == ["gpt-6-luna", "claude-haiku-5-5"]


def test_text_is_only_cut_for_the_model_with_the_most_room():
    history = [Turn(role="user", text="x" * 100_000)] * 7
    limits = {"max_input_tokens": 500_000}
    for bindings in ([HAIKU, OPUS], [OPUS, HAIKU]):
        config = parsed(*bindings, limits=limits)
        prepared = prepare(config, {"user_message": "Hi"}, history)
        assert len(prepared.messages) == 9
        chosen, _ = candidates(config, {}, prepared.estimated_tokens)
        assert [b.model for b in chosen] == ["claude-opus-5-5"]
    fixed = config.canonical() | {"models": {"strategy": "fixed", "bindings": [HAIKU]}}
    small = prepare(HarnessConfig.model_validate(fixed), {"user_message": "Hi"}, history)
    assert len(small.messages) == 8


def test_whatever_can_be_prepared_fits_a_model():
    for bindings in ([LUNA, HAIKU, OPUS, LOCAL], [HAIKU], [LOCAL, OWN], [OPUS, HAIKU]):
        config = parsed(*bindings)
        limit = draft_budget(config).input_limit
        for tokens in (1, 333, limit // 3, limit - 1, limit):
            assert candidates(config, {}, tokens)[0]


def test_the_budget_shows_the_dearest_call():
    dear = draft_budget(parsed(LUNA, ASTRA)).max_call_cost_usd
    assert dear == draft_budget(parsed(ASTRA, LUNA)).max_call_cost_usd
    assert dear == pytest.approx((32_000 * 12.5 + 4_096 * 50) / 1e6)
    assert draft_budget(parsed(LUNA, OWN)).max_call_cost_usd is None


def codes(config: HarnessConfig) -> set[tuple[str, str]]:
    return {(i.path, i.code) for i in validate(config) if i.module == "models"}


def test_what_cannot_work_is_said():
    assert codes(parsed(SOL)) == {("models.bindings", "no_choice")}
    assert codes(parsed(OWN, {**OWN, "id": "b"})) == {("models.bindings", "price_unknown")}
    assert codes(parsed(LUNA, OWN)) == {("models.bindings[1].model", "price_unknown")}
    assert codes(parsed(LUNA, LOCAL)) == set()
    wordy = {"system": "x" * 100_000, "developer": "y" * 100_000, "task": "z" * 100_000}
    limits = {"max_input_tokens": 500_000, "max_output_tokens": 60_000}
    tight = {**HAIKU, "parameters": {"max_output_tokens": 60_000}}
    assert ("models.bindings[1].model", "never_fits") not in codes(
        parsed(OPUS, tight, instructions=wordy, limits=limits)
    )
    assert codes(parsed(LUNA, OPUS, instructions=wordy, limits={"max_input_tokens": 90_000})) == {
        ("models.bindings[1].model", "never_fits")
    }


def test_older_configurations_load_as_they_were():
    stored = HarnessConfig().canonical()
    del stored["reliability"]["circuit_breaker"]
    assert load_config(stored) == HarnessConfig()


def test_every_model_can_be_called():
    assert [i for i, _ in reachable(parsed(LUNA, OWN, LOCAL))] == [0, 1, 2]


async def test_a_run_moves_to_the_next_cheapest(sign_up: SignUp, api_server):
    ada = await with_key(sign_up, "openai")
    models = [{**b, "credential": "key"} for b in (ASTRA, SOL, LUNA)]
    cfg = {
        "instructions": {"system": "Be kind."},
        "models": {"strategy": "cheapest", "bindings": models},
    }
    api_server.script = [refuses(400, {"code": None, "message": "No."}), SAYS["openai"]("Yes")]
    _, result = await run(ada, cfg)
    assert [a["model"] for a in api_server.asked] == ["gpt-6-luna", "gpt-6-sol"]
    assert (result["output"], result["run"]["model"]) == ("Yes", "gpt-6-sol")
    steps = result["run"]["steps"]
    [routing] = [s for s in steps if s.get("state") == "routing"]
    assert routing["detail"].startswith("gpt-6-luna: the cheapest that fits. In order: ")
    assert [(s["model"], s["then"]) for s in steps if s["type"] == "failure"] == [
        ("gpt-6-luna", "fallback")
    ]


async def test_a_local_model_gets_room_for_its_own_tokens(
    sign_up: SignUp, ollama: FakeOllama, api_server, monkeypatch: pytest.MonkeyPatch
):
    """Ollama drops the start of a prompt that is over the size it was given."""
    monkeypatch.setitem(SHOW["model_info"], "llama.context_length", 131_072)
    ada = await with_key(sign_up, "openai")
    cfg = {
        "instructions": {"system": "Be kind."},
        "models": {"strategy": "cheapest", "bindings": [{**LUNA, "credential": "key"}, LOCAL]},
        "limits": {"max_output_tokens": 1_000},
    }
    ollama.script = [says("Hi")]
    # 7,500 tokens for the GPT model it was sized for, and 12,000 for the local one.
    await run(ada, cfg, values={"user_message": "x" * 30_000})
    assert ollama.asked[0]["options"]["num_ctx"] == 16_384
