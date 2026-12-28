"""What is known about each model: limits, accepted parameters and list prices.

Facts are copied by hand from the provider's own documentation, and `CHECKED_ON` says when. A model
that is not listed is unknown, not unsupported: nothing is guessed about it, and callers must say
that its limits were not checked.

Only Anthropic models are listed so far. Prices are the first-party API's list prices.
"""

from datetime import date
from enum import StrEnum
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from tyrantera.harness.domain.config import Effort, Provider

CHECKED_ON = date(2026, 12, 25)
SOURCE = "https://platform.claude.com/docs/en/models/overview"

# Average characters per token. The provider publishes 1M tokens as about 2.5M characters on its
# current tokenizer, which yields about 30% more tokens than the one before it.
CURRENT_TOKENIZER = 2.5
PREVIOUS_TOKENIZER = 3.25

ParameterName = Literal[
    "max_output_tokens",
    "temperature",
    "top_p",
    "stop",
    "seed",
    "frequency_penalty",
    "presence_penalty",
    "reasoning_effort",
]


class Lifecycle(StrEnum):
    active = "active"
    deprecated = "deprecated"
    retired = "retired"


class Price(BaseModel):
    """US dollars per million tokens, for calls with more input than `above_input_tokens`."""

    model_config = ConfigDict(frozen=True)

    above_input_tokens: int = 0
    input: float
    output: float


class ModelSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: Provider
    id: str
    aliases: tuple[str, ...] = ()
    name: str
    lifecycle: Lifecycle = Lifecycle.active
    retires_on: date | None = Field(
        default=None, description="Set once the provider has announced a date, or has passed it."
    )
    limited_access: bool = False
    context_window: int
    max_output_tokens: int
    parameters: tuple[ParameterName, ...]
    efforts: tuple[Effort, ...] = ()
    default_effort: Effort | None = None
    adaptive_thinking: bool = Field(
        default=False, description="Whether the model decides for itself when to think."
    )
    prices: tuple[Price, ...] = Field(description="Ordered by `above_input_tokens`.")
    characters_per_token: float

    def price_for(self, input_tokens: int) -> Price:
        return [p for p in self.prices if input_tokens >= p.above_input_tokens][-1]


_ALL_EFFORTS: tuple[Effort, ...] = ("low", "medium", "high", "xhigh", "max")
_ALL_PARAMETERS: tuple[ParameterName, ...] = get_args(ParameterName)


class ApiLimits(BaseModel):
    """What a provider's API takes at all. One of its models may take less."""

    model_config = ConfigDict(frozen=True)

    parameters: tuple[ParameterName, ...]
    efforts: tuple[Effort, ...] = _ALL_EFFORTS


_RESPONSES_API = ApiLimits(
    parameters=("max_output_tokens", "temperature", "top_p", "reasoning_effort")
)
API_LIMITS: dict[Provider, ApiLimits] = {
    Provider.anthropic: ApiLimits(parameters=("max_output_tokens", "stop", "reasoning_effort")),
    Provider.openai: _RESPONSES_API,
    Provider.azure: _RESPONSES_API,
    Provider.google_gemini: ApiLimits(
        parameters=_ALL_PARAMETERS, efforts=("low", "medium", "high", "xhigh")
    ),
    Provider.openai_compatible: ApiLimits(parameters=_ALL_PARAMETERS),
    Provider.self_hosted: ApiLimits(parameters=_ALL_PARAMETERS),
    Provider.ollama: ApiLimits(
        parameters=_ALL_PARAMETERS, efforts=("low", "medium", "high", "max")
    ),
}


def _claude(
    id: str,
    name: str,
    price: tuple[float, float],
    *,
    default_effort: Effort | None = "high",
    efforts: tuple[Effort, ...] = _ALL_EFFORTS,
    adaptive_thinking: bool = True,
    context_window: int = 1_000_000,
    max_output_tokens: int = 128_000,
    characters_per_token: float = CURRENT_TOKENIZER,
    aliases: tuple[str, ...] = (),
    lifecycle: Lifecycle = Lifecycle.active,
    retires_on: date | None = None,
    limited_access: bool = False,
    long_prompt: Price | None = None,
) -> ModelSpec:
    # The Messages API has no seed or penalties, and its current version (2026-10-21) refuses
    # temperature and top_p on every model.
    parameters: tuple[ParameterName, ...] = ("max_output_tokens", "stop")
    base = Price(input=price[0], output=price[1])
    return ModelSpec(
        provider=Provider.anthropic,
        id=id,
        aliases=aliases,
        name=name,
        lifecycle=lifecycle,
        retires_on=retires_on,
        limited_access=limited_access,
        context_window=context_window,
        max_output_tokens=max_output_tokens,
        parameters=(*parameters, "reasoning_effort") if efforts else parameters,
        efforts=efforts,
        default_effort=default_effort if efforts else None,
        adaptive_thinking=adaptive_thinking,
        prices=(base, long_prompt) if long_prompt else (base,),
        characters_per_token=characters_per_token,
    )


MODELS: tuple[ModelSpec, ...] = (
    _claude("claude-opus-5-6", "Claude Opus 5.6", (4, 20), default_effort="medium"),
    _claude("claude-sonnet-5-6", "Claude Sonnet 5.6", (2, 10), default_effort="medium"),
    _claude(
        "claude-haiku-5-5",
        "Claude Haiku 5.5",
        (0.10, 0.50),
        default_effort="medium",
        long_prompt=Price(above_input_tokens=100_001, input=0.50, output=2.50),
    ),
    _claude("claude-fable-5-2", "Claude Fable 5.2", (8, 40)),
    _claude("claude-mythos-5-2", "Claude Mythos 5.2", (8, 40), limited_access=True),
    _claude("claude-opus-5-5", "Claude Opus 5.5", (4, 20), default_effort="medium"),
    _claude("claude-sonnet-5-5", "Claude Sonnet 5.5", (2, 10)),
    _claude("claude-fable-5-1", "Claude Fable 5.1", (10, 50)),
    _claude("claude-mythos-5-1", "Claude Mythos 5.1", (10, 50), limited_access=True),
    _claude("claude-fable-5", "Claude Fable 5", (10, 50)),
    _claude("claude-mythos-5", "Claude Mythos 5", (10, 50), limited_access=True),
    _claude("claude-opus-5", "Claude Opus 5", (5, 25)),
    _claude("claude-sonnet-5", "Claude Sonnet 5", (2, 10)),
    _claude("claude-opus-4-8", "Claude Opus 4.8", (5, 25)),
    _claude("claude-opus-4-7", "Claude Opus 4.7", (5, 25)),
    _claude(
        "claude-opus-4-6",
        "Claude Opus 4.6",
        (5, 25),
        efforts=("low", "medium", "high", "max"),
        characters_per_token=PREVIOUS_TOKENIZER,
    ),
    _claude(
        "claude-sonnet-4-6",
        "Claude Sonnet 4.6",
        (3, 15),
        efforts=("low", "medium", "high", "max"),
        characters_per_token=PREVIOUS_TOKENIZER,
    ),
    _claude(
        "claude-haiku-4-5",
        "Claude Haiku 4.5",
        (1, 5),
        efforts=(),
        adaptive_thinking=False,
        context_window=200_000,
        max_output_tokens=64_000,
        characters_per_token=PREVIOUS_TOKENIZER,
        aliases=("claude-haiku-4-5-20251001",),
    ),
    _claude(
        "claude-opus-4-5",
        "Claude Opus 4.5",
        (5, 25),
        efforts=("low", "medium", "high"),
        adaptive_thinking=False,
        context_window=200_000,
        max_output_tokens=64_000,
        characters_per_token=PREVIOUS_TOKENIZER,
        aliases=("claude-opus-4-5-20251101",),
        lifecycle=Lifecycle.deprecated,
        retires_on=date(2027, 1, 22),
    ),
    _claude(
        "claude-sonnet-4-5",
        "Claude Sonnet 4.5",
        (3, 15),
        efforts=(),
        adaptive_thinking=False,
        context_window=200_000,
        max_output_tokens=64_000,
        characters_per_token=PREVIOUS_TOKENIZER,
        aliases=("claude-sonnet-4-5-20250929",),
        lifecycle=Lifecycle.retired,
        retires_on=date(2026, 11, 30),
    ),
)

_BY_ID = {(m.provider, name): m for m in MODELS for name in (m.id, *m.aliases)}
# Providers whose models are listed, so an unlisted ID there is worth a second look.
LISTED_PROVIDERS = frozenset(m.provider for m in MODELS)


def find_model(provider: Provider, model: str) -> ModelSpec | None:
    return _BY_ID.get((provider, model))
