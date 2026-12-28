"""Where the input tokens go, and the most one model call can cost.

Counts are estimates from an average number of characters per token. An exact count needs the
provider's own counting endpoint, which arrives with the provider adapters.
"""

import json
import math
from collections.abc import Sequence
from datetime import UTC, date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from tyrantera.harness.domain.config import HarnessConfig, ModelBinding, Provider
from tyrantera.harness.domain.prompt import Section, ValueState
from tyrantera.harness.domain.registry import CURRENT_TOKENIZER, ModelSpec, find_model


class BudgetKey(StrEnum):
    system = "system"
    behaviour = "behaviour"
    developer = "developer"
    conditional = "conditional"
    task = "task"
    tools = "tools"
    output_schema = "output_schema"


class BudgetPart(BaseModel):
    key: BudgetKey
    estimated_tokens: int


class Budget(BaseModel):
    """For the first model, which is the one that answers unless a rule or a failure moves on."""

    context_window: int | None = Field(description="Null when the model is not in the registry.")
    input_limit: int = Field(
        description="The harness limit, or less when the model has no room for it."
    )
    output_reserved: int
    parts: list[BudgetPart]
    estimated_tokens: int
    remaining: int = Field(description="Left for history and other sources. Can be negative.")
    max_call_cost_usd: float | None = Field(
        description="List price of one call that uses both limits in full, with none of it cached."
    )


def output_tokens(config: HarnessConfig, binding: ModelBinding | None) -> int:
    requested = binding.parameters.max_output_tokens if binding else None
    return config.limits.max_output_tokens if requested is None else requested


def call_cost(
    binding: ModelBinding,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    cached: int | None = None,
    cache_written: int | None = None,
    on: date | None = None,
) -> float | None:
    """What one call costs at list price in US dollars, or None when that cannot be known.

    `cached` and `cache_written` are parts of the input. Where writing costs extra and the count is
    not known, all other input is taken as written, so the estimate is never too low for that.
    """
    if binding.provider == Provider.ollama:
        return 0.0  # It runs on the person's own machine.
    spec = find_model(binding.provider, binding.model)
    if spec is None or input_tokens is None or output_tokens is None:
        return None
    price = spec.price_for(input_tokens, on or datetime.now(UTC).date())
    read = min(cached or 0, input_tokens) if price.cached_input is not None else 0
    written = 0
    if price.cache_write is not None:
        rest = input_tokens - read
        if cache_written is None:
            caches = binding.prompt_cache or not spec.cache_on_request
            cache_written = rest if caches and input_tokens >= price.cache_write_minimum else 0
        written = min(cache_written, rest)
    total = (
        (input_tokens - read - written) * price.input
        + read * (price.cached_input or 0)
        + written * (price.cache_write or 0)
        + output_tokens * price.output
    )
    return total / 1_000_000


def _first_model(config: HarnessConfig) -> tuple[ModelBinding | None, ModelSpec | None]:
    binding = config.models.bindings[0] if config.models.bindings else None
    return binding, find_model(binding.provider, binding.model) if binding else None


def characters_per_token(config: HarnessConfig) -> float:
    _, spec = _first_model(config)
    return spec.characters_per_token if spec else CURRENT_TOKENIZER


def _tokens(characters: int, spec: ModelSpec | None) -> int:
    return math.ceil(characters / (spec.characters_per_token if spec else CURRENT_TOKENIZER))


def estimate(config: HarnessConfig, sections: Sequence[Section]) -> Budget:
    binding, spec = _first_model(config)

    parts = [
        BudgetPart(key=BudgetKey(s.key.value), estimated_tokens=_tokens(_known_characters(s), spec))
        for s in sections
    ]
    tools = [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        for t in config.tools.items
        if t.enabled
    ]
    if tools:
        text = json.dumps(tools, ensure_ascii=False)
        parts.append(BudgetPart(key=BudgetKey.tools, estimated_tokens=_tokens(len(text), spec)))
    if config.output.format == "json" and config.output.json_schema is not None:
        text = json.dumps(config.output.json_schema, ensure_ascii=False)
        parts.append(
            BudgetPart(key=BudgetKey.output_schema, estimated_tokens=_tokens(len(text), spec))
        )
    parts = [p for p in parts if p.estimated_tokens]

    reserved = output_tokens(config, binding)
    limit = config.limits.max_input_tokens
    cost = None
    if binding and spec:
        limit = max(0, min(limit, spec.max_input_tokens or limit, spec.context_window - reserved))
        cost = call_cost(binding, limit, reserved)
    total = sum(p.estimated_tokens for p in parts)
    return Budget(
        context_window=spec.context_window if spec else None,
        input_limit=limit,
        output_reserved=reserved,
        parts=parts,
        estimated_tokens=total,
        remaining=limit - total,
        max_call_cost_usd=cost,
    )


def _known_characters(section: Section) -> int:
    """Leaves out placeholders that have no value, since their length is unknown."""
    unknown = (ValueState.missing, ValueState.undeclared)
    return sum(len(s.text) for s in section.segments if s.state not in unknown)
