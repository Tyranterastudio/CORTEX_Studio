import random
import re
import time
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy import text as sql

from tests.conftest import SignUp
from tyrantera.harness.domain.budget import call_cost, estimate
from tyrantera.harness.domain.condition import matches
from tyrantera.harness.domain.config import Behaviour, Condition, HarnessConfig, Provider
from tyrantera.harness.domain.prompt import (
    Section,
    SectionKey,
    behaviour_instructions,
    conditions_met,
    render,
    value_problems,
)
from tyrantera.harness.domain.registry import MODELS, SOURCES, find_model
from tyrantera.harness.domain.template import fragment_uses, placeholders, split
from tyrantera.harness.domain.validation import draft_budget, validate

TODAY = date(2026, 12, 28)


def config(model: str = "claude-opus-5-6", provider: str = "anthropic", **modules) -> HarnessConfig:
    parameters = modules.pop("parameters", {})
    binding = {"id": "main", "provider": provider, "model": model, "parameters": parameters}
    return HarnessConfig.model_validate(
        {"instructions": {"system": "Help."}, "models": {"bindings": [binding]}} | modules
    )


def codes(c: HarnessConfig) -> set[tuple[str, str]]:
    return {(i.path, i.code) for i in validate(c)}


def text(section: Section) -> str:
    return "".join(s.text for s in section.segments)


def by_key(sections: list[Section]) -> dict[str, str]:
    return {s.key.value: text(s) for s in sections}


# Registry


def test_registry_is_consistent():
    names = [(m.provider, n) for m in MODELS for n in (m.id, *m.aliases)]
    assert len(names) == len(set(names))
    for m in MODELS:
        assert m.max_output_tokens < m.context_window
        steps = [(p.from_date or date.min, p.above_input_tokens) for p in m.prices]
        assert steps == sorted(set(steps)) and steps[0] == (date.min, 0)
        # Every date brings a price for short input, since it replaces all before it.
        assert {d for d, _ in steps} == {d for d, above in steps if above == 0}
        assert m.provider in SOURCES
        assert ("reasoning_effort" in m.parameters) == bool(m.efforts)
        assert m.default_effort is None or m.default_effort in m.efforts


def test_alias_and_provider_are_part_of_the_lookup():
    dated = find_model(Provider.anthropic, "claude-haiku-4-5-20251001")
    assert dated is not None and dated.id == "claude-haiku-4-5"
    assert find_model(Provider.azure, "claude-opus-5-6") is None


def test_long_prompt_price_starts_above_the_threshold():
    haiku = find_model(Provider.anthropic, "claude-haiku-5-5")
    assert haiku is not None
    assert haiku.price_for(100_000, TODAY).input == 0.10
    assert haiku.price_for(100_001, TODAY).input == 0.50


def cost(provider: str, model: str, used: tuple[int, int], **more) -> float | None:
    binding = config(model, provider).models.bindings[0]
    return call_cost(binding, *used, **{"on": TODAY, **more})


@pytest.mark.parametrize(
    ("used", "more", "expected"),
    [
        # Each token is billed once: 2,000 read, 1,000 written and 7,000 plain.
        (
            (10_000, 1_000),
            {"cached": 2_000, "cache_written": 1_000},
            0.0002 + 0.0025 + 0.014 + 0.01,
        ),
        # Without a report of what was written, all of it may have been.
        ((10_000, 1_000), {}, 0.025 + 0.01),
        # Too short to be kept.
        ((1_000, 1_000), {}, 0.002 + 0.01),
        # A long prompt changes the price of everything in the call.
        ((300_000, 1_000), {"cached": 300_000}, 0.06 + 0.015),
        # A count that cannot be right never makes the cost negative.
        ((2_000, 0), {"cached": 9_000, "cache_written": 9_000}, 0.0002),
    ],
)
def test_cached_input_is_priced_apart(used, more, expected):
    assert cost("openai", "gpt-6.2-sol", used, **more) == pytest.approx(expected)


def test_claude_input_is_only_taken_as_kept_when_the_harness_asks_for_it():
    plain = config().models.bindings[0]
    caching = plain.model_copy(update={"prompt_cache": True})
    most = [call_cost(b, 10_000, 0, on=TODAY) for b in (plain, caching)]
    assert most == pytest.approx([0.04, 0.05])
    # Too short for this model to keep.
    assert call_cost(caching, 500, 0, on=TODAY) == pytest.approx(0.002)


def test_asking_another_provider_to_cache_is_reported():
    asked = {"id": "main", "provider": "openai", "model": "gpt-6.2-sol", "prompt_cache": True}
    c = config(models={"bindings": [asked]})
    assert codes(c) == {("models.bindings[0].prompt_cache", "setting_unused")}


@pytest.mark.parametrize(
    ("model", "day", "expected"),
    [
        ("gemini-3.8-flash", date(2026, 12, 31), 0.0075),
        ("gemini-3.8-flash", date(2027, 1, 1), 0.015),
        ("gemini-4-neon", date(2027, 1, 11), 0.03),
        ("gemini-4-neon", date(2027, 1, 12), 0.0375),
    ],
)
def test_a_price_changes_on_its_date(model, day, expected):
    assert cost("google_gemini", model, (10_000, 0), on=day) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        (config(), set()),
        (config("claude-opus-9"), {("models.bindings[0].model", "model_unknown")}),
        # An unlisted provider's models cannot be judged, so nothing is claimed about them.
        (config("my-llm", "self_hosted", parameters={"temperature": 1}), set()),
        (
            config(parameters={"temperature": 0.0, "seed": 1, "stop": ["END"]}),
            {
                ("models.bindings[0].parameters.temperature", "parameter_unsupported"),
                ("models.bindings[0].parameters.seed", "parameter_unsupported"),
            },
        ),
        (config(parameters={"reasoning_effort": "max"}), set()),
        (
            config("claude-sonnet-4-6", parameters={"reasoning_effort": "xhigh"}),
            {("models.bindings[0].parameters.reasoning_effort", "effort_unsupported")},
        ),
        (
            config("claude-haiku-4-5", parameters={"reasoning_effort": "low"}),
            {("models.bindings[0].parameters.reasoning_effort", "parameter_unsupported")},
        ),
        (config("claude-opus-4-5"), {("models.bindings[0].model", "model_deprecated")}),
        (config("claude-sonnet-4-5"), {("models.bindings[0].model", "model_retired")}),
        (config("claude-mythos-5-2"), {("models.bindings[0].model", "model_limited")}),
        (
            config(limits={"max_output_tokens": 128_001}),
            {("limits.max_output_tokens", "over_model_output")},
        ),
        (
            config(
                parameters={"max_output_tokens": 128_001}, limits={"max_output_tokens": 200_000}
            ),
            {("models.bindings[0].parameters.max_output_tokens", "over_model_output")},
        ),
        (config("gpt-6.2-sol", "openai", parameters={"reasoning_effort": "max"}), set()),
        (
            config("gpt-6.2-sol", "openai", parameters={"temperature": 0.5}),
            {("models.bindings[0].parameters.temperature", "parameter_unsupported")},
        ),
        (config("gpt-9", "openai"), {("models.bindings[0].model", "model_unknown")}),
        (
            config("gpt-6.2-sol", "openai", limits={"max_input_tokens": 922_001}),
            {("limits.max_input_tokens", "over_context_window")},
        ),
        (
            config("gemini-4-carbon", "google_gemini", parameters={"top_p": 0.5, "seed": 1}),
            {("models.bindings[0].parameters.top_p", "parameter_unsupported")},
        ),
        (
            config("gemini-4-carbon", "google_gemini", parameters={"reasoning_effort": "xhigh"}),
            {("models.bindings[0].parameters.reasoning_effort", "effort_unsupported")},
        ),
        (
            config("claude-haiku-4-5", limits={"max_input_tokens": 200_000}),
            {("limits.max_input_tokens", "over_context_window")},
        ),
    ],
)
def test_bindings_are_checked_against_the_registry(candidate, expected):
    assert codes(candidate) == expected


# Prompts


def test_split_keeps_every_character():
    text = "a {{ x }} {{Bad Name}} b{{y}}"
    parts = list(split(text))
    assert "".join(raw for raw, _ in parts) == text
    assert [name for _, name in parts if name] == ["x", "y"]


def test_unclosed_braces_do_not_stall_the_parser():
    started = time.monotonic()
    for text in ("{{", "{", "}", "{{ "):
        placeholders(text * (1_000_000 // len(text)))
    # It took 9 seconds together, and now a fraction of one.
    assert time.monotonic() - started < 3


def test_placeholders_are_found_as_by_their_plain_pattern():
    """The pattern reads well but is slow on text full of open braces."""
    pattern = re.compile(r"\{\{(.{0,200}?)\}\}", re.DOTALL)
    pick = random.Random(4)  # noqa: S311
    pieces = ["{{", "}}", "{", "}", " ", "a", "name", "> frag", "\n", "{{a}}", "x" * 198, "z" * 200]
    for _ in range(3_000):
        text = "".join(pick.choices(pieces, k=pick.randint(1, 30)))
        names = [m.group(1).strip() for m in pattern.finditer(text)]
        variables = [n for n in names if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", n)]
        assert [name for _, name in split(text) if name] == variables
        fragments = [re.fullmatch(r">\s*([a-z][a-z0-9_-]{0,63})", n) for n in names]
        assert fragment_uses(text) == [f.group(1) for f in fragments if f]
        assert "".join(raw for raw, _ in split(text)) == text


def test_render_resolves_values_in_order_of_precedence():
    c = config(
        instructions={
            "system": "{{given}} {{fallback}} {{absent}} {{typo}} {{key}}",
            "task": "Q: {{user_message}}",
            "variables": [
                {"name": "given"},
                {"name": "fallback", "required": False, "default": {"a": 1}},
                {"name": "absent"},
                {"name": "key", "sensitive": True},
            ],
        }
    )
    sections = render(c, {"given": "yes", "key": "hunter2", "user_message": "Hi {{given}}"})
    assert [s.key.value for s in sections] == ["system", "behaviour", "task"]
    system = sections[0]
    assert text(system) == 'yes {"a": 1} {{absent}} {{typo}} [redacted]'
    states = {s.variable: s.state.value for s in system.segments if s.variable and s.state}
    assert states == {
        "given": "given",
        "fallback": "default",
        "absent": "missing",
        "typo": "undeclared",
        "key": "redacted",
    }
    # A value is never treated as a template.
    assert by_key(sections)["task"] == "Q: Hi {{given}}"


def test_without_a_task_template_the_message_is_sent_as_is():
    assert by_key(render(config(), {"user_message": "Hello"}))["task"] == "Hello"


def test_every_behaviour_choice_has_an_instruction_or_is_neutral():
    silent = {("tone", "neutral"), ("verbosity", "balanced"), ("citations", "off")}
    base = {"uncertainty": "decline", "refusal": "brief"}
    schema = Behaviour.model_json_schema()["properties"]
    for field in ("tone", "verbosity", "uncertainty", "refusal", "citations"):
        texts = {
            v: behaviour_instructions(Behaviour.model_validate({**base, field: v}))
            for v in schema[field]["enum"]
        }
        assert len(set(texts.values())) == len(texts), field
        for value, lines in texts.items():
            assert lines.count("\n") == (1 if (field, value) in silent or field in base else 2)


def test_repeated_long_defaults_are_measured_without_being_built():
    variable = {"name": "v", "required": False, "default": "x" * 500_000}
    c = config(instructions={"system": "{{v}}" * 20_000, "variables": [variable]})
    assert ("context.sources", "fixed_over_limit") in codes(c)


def test_value_problems_never_quote_the_value():
    c = config(instructions={"system": "x", "variables": [{"name": "n", "type": "number"}]})
    problems = value_problems(c, {"n": "s3cret", "other": 1, "user_message": 5})
    assert set(problems) == {"n", "other", "user_message"}
    assert "s3cret" not in str(problems)
    assert set(value_problems(c, {})) == {"n"}


# Budget


def test_budget_adds_up_and_prices_a_full_call():
    c = config(
        tools={"items": [{"name": "a"}, {"name": "b", "enabled": False}]},
        output={"format": "json", "json_schema": {"type": "object"}},
        limits={"max_input_tokens": 100_000, "max_output_tokens": 10_000},
    )
    b = estimate(c, render(c, {"user_message": "x" * 25}))
    parts = {p.key.value: p.estimated_tokens for p in b.parts}
    assert parts["task"] == 10
    assert set(parts) == {"system", "behaviour", "task", "tools", "output_schema"}
    assert b.estimated_tokens == sum(parts.values())
    assert b.remaining == 100_000 - b.estimated_tokens
    assert b.max_call_cost_usd == pytest.approx(0.4 + 0.2)


def test_budget_input_limit_leaves_room_for_output():
    c = config("claude-haiku-4-5", limits={"max_input_tokens": 200_000, "max_output_tokens": 4_000})
    assert estimate(c, []).input_limit == 196_000


def test_budget_for_an_unlisted_model_claims_no_window_or_price():
    b = estimate(config("my-llm", "self_hosted"), [])
    assert b.context_window is None and b.max_call_cost_usd is None


def test_instructions_over_the_input_limit_are_reported():
    c = config(instructions={"system": "x" * 1_000}, limits={"max_input_tokens": 100})
    assert ("context.sources", "fixed_over_limit") in codes(c)


# API


async def test_preview_and_registry_endpoints(sign_up: SignUp):
    ada = await sign_up("Ada")
    listed = (await ada.http.get("/v1/models")).json()
    assert set(listed["sources"]) == {
        "anthropic",
        "openai",
        "google_gemini",
    } and "claude-opus-5-6" in {m["id"] for m in listed["models"]}

    body = {
        "config": {
            "instructions": {
                "system": "Key {{key}}",
                "variables": [{"name": "key", "sensitive": True}],
            }
        },
        "values": {"key": "hunter2", "user_message": "Hi"},
    }
    response = await ada.http.post("/v1/harness-config/preview", json=body)
    assert response.status_code == 200
    assert "hunter2" not in response.text
    assert response.json()["sections"][0]["segments"][1]["state"] == "redacted"

    body["config"]["instructions"]["system"] = "{{user_message}}" * 2_000
    body["values"] = {"user_message": "x" * 10_000}
    response = await ada.http.post("/v1/harness-config/preview", json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "preview_too_large")


@pytest.mark.parametrize(
    "value", ['"\\ud800"', "[" * 5_000 + "]" * 5_000, '"a\\u0000b"', "1e999", "NaN"]
)
async def test_odd_test_values_never_crash_the_preview(sign_up: SignUp, value: str):
    ada = await sign_up("Ada")
    config_json = (
        '{"instructions": {"system": "{{v}}", "variables": [{"name": "v", "type": "array"}]}}'
    )
    response = await ada.http.post(
        "/v1/harness-config/preview",
        content=f'{{"config": {config_json}, "values": {{"v": {value}}}}}',
        headers={"Content-Type": "application/json"},
    )
    # Deep nesting is refused by the JSON parser on Windows (400) and by our own checks elsewhere.
    assert response.status_code in (200, 400, 422)


async def test_unencodable_json_in_a_config_is_a_client_error(sign_up: SignUp):
    ada = await sign_up("Ada")
    response = await ada.http.post(
        "/v1/harness-config/validate",
        content='{"instructions": {"variables": [{"name": "v", "default": "\\ud800"}]}}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


def conditional(when: dict, text: str = "Offer a call back.") -> dict:
    return {
        "system": "Help.",
        "variables": [
            {"name": "tier", "required": False, "default": "free"},
            {"name": "orders", "type": "number", "required": False},
        ],
        "conditional": [{"id": "vip", "when": when, "text": text}],
    }


@pytest.mark.parametrize(
    ("operator", "expected", "value", "met"),
    [
        ("equals", "gold", "gold", True),
        ("equals", 1, True, False),
        ("not_equals", "gold", "free", True),
        ("not_equals", "gold", None, False),
        ("in", ["gold", "silver"], "silver", True),
        ("in", [1], True, False),
        ("greater_than", 3, 4, True),
        ("greater_than", 3, 3, False),
        ("greater_than", 0, True, False),
        ("less_than", 3, 2.5, True),
        ("less_than", 3, "2", False),
    ],
)
def test_conditions(operator: str, expected: object, value: object, met: bool):
    condition = Condition.model_validate({"variable": "x", "operator": operator, "value": expected})
    assert matches(condition, value) is met


def test_conditional_instructions_apply_from_values_and_defaults():
    when = {"variable": "tier", "operator": "equals", "value": "gold"}
    c = config(instructions=conditional(when, "Tier {{tier}} gets a call back."))
    assert SectionKey.conditional not in by_key(render(c, {}))
    assert by_key(render(c, {"tier": "gold"}))["conditional"] == "Tier gold gets a call back."
    # The budget allows for the longest case.
    assert "conditional" in {p.key for p in draft_budget(c).parts}

    on_default = config(instructions=conditional({**when, "value": "free"}))
    assert conditions_met(on_default, {}) == [True]


@pytest.mark.parametrize(
    ("when", "path"),
    [
        ({"variable": "gone", "operator": "equals", "value": 1}, "variable"),
        ({"variable": "tier", "operator": "equals", "value": 1}, "value"),
        ({"variable": "tier", "operator": "in", "value": "gold"}, "value"),
        ({"variable": "tier", "operator": "in", "value": ["gold", 2]}, "value"),
        ({"variable": "tier", "operator": "greater_than", "value": 1}, "variable"),
        ({"variable": "orders", "operator": "less_than", "value": "1"}, "value"),
    ],
)
def test_conditions_that_cannot_work_are_errors(when: dict, path: str):
    errors = {
        i.path for i in validate(config(instructions=conditional(when))) if i.severity == "error"
    }
    assert errors == {f"instructions.conditional[0].when.{path}"}


async def test_revisions_saved_before_a_field_existed_still_load(sign_up: SignUp, app: FastAPI):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    async with app.state.sessionmaker() as session:
        for statement in (
            "ALTER TABLE harness_revisions DISABLE TRIGGER USER",
            "UPDATE harness_revisions SET config = config #- '{instructions,conditional}'",
            "ALTER TABLE harness_revisions ENABLE TRIGGER USER",
        ):
            await session.execute(sql(statement))
        await session.commit()

    loaded = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}")).json()
    assert loaded["config"]["instructions"]["conditional"] == []
    unchanged = await ada.save(loaded, loaded["config"])
    assert unchanged.json()["head_revision"] == 1
