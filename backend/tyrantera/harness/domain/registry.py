"""What is known about each model: limits, accepted parameters and list prices.

Facts are copied by hand from the provider's own documentation, and `SOURCES` says when. A model
that is not listed is unknown, not unsupported: nothing is guessed about it, and callers must say
that its limits were not checked.

Anthropic, OpenAI and Gemini models are listed. Prices are the list prices of each provider's own
API at its standard tier, so the same model on Azure has no price here.
"""

from datetime import date
from enum import StrEnum
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from tyrantera.harness.domain.config import Effort, Provider

# Average characters per token. Anthropic publishes 1M tokens as about 2.5M characters on its
# current tokenizer, which yields about 30% more tokens than the one before it.
CURRENT_TOKENIZER = 2.5
PREVIOUS_TOKENIZER = 3.25
# OpenAI and Google both say about four, for English text.
FOUR_CHARACTERS = 4.0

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


class Source(BaseModel):
    model_config = ConfigDict(frozen=True)

    checked_on: date = Field(description="When these facts were last compared with the source.")
    url: str


SOURCES: dict[Provider, Source] = {
    Provider.anthropic: Source(
        checked_on=date(2026, 12, 25),
        url="https://platform.claude.com/docs/en/models/overview",
    ),
    Provider.openai: Source(
        checked_on=date(2026, 12, 28), url="https://developers.openai.com/api/docs/pricing"
    ),
    Provider.google_gemini: Source(
        checked_on=date(2026, 12, 28), url="https://aistudio.google.com/docs/pricing"
    ),
}


class Price(BaseModel):
    """US dollars per million tokens, for calls with `above_input_tokens` of input or more."""

    model_config = ConfigDict(frozen=True)

    from_date: date | None = Field(
        default=None, description="When it takes over from the price before it."
    )
    above_input_tokens: int = 0
    input: float
    output: float
    cached_input: float | None = Field(
        default=None, description="For input the provider had kept. Null counts it as other input."
    )
    cache_write: float | None = Field(
        default=None, description="For input the provider keeps for later, when that costs more."
    )
    cache_write_minimum: int = Field(
        default=0, description="Shorter input than this is never kept."
    )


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
    context_window: int = Field(description="Input and output together.")
    max_input_tokens: int | None = Field(
        default=None, description="Set when input has a limit of its own."
    )
    max_output_tokens: int
    parameters: tuple[ParameterName, ...]
    efforts: tuple[Effort, ...] = ()
    default_effort: Effort | None = None
    adaptive_thinking: bool = Field(
        default=False, description="Whether the Claude API takes its adaptive thinking setting."
    )
    prices: tuple[Price, ...] = Field(
        description="Ordered by `from_date`, then `above_input_tokens`. A date replaces all before."
    )
    characters_per_token: float
    cache_on_request: bool = Field(
        default=False, description="Whether input is only cached when a harness asks for it."
    )

    def price_for(self, input_tokens: int, on: date) -> Price:
        in_force = [p for p in self.prices if p.from_date is None or p.from_date <= on]
        newest = [p for p in in_force if p.from_date == in_force[-1].from_date]
        return [p for p in newest if input_tokens >= p.above_input_tokens][-1]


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
    price: tuple[float, float, float],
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
    long_prompt: tuple[int, float, float, float] | None = None,
    cache_minimum: int = 512,
) -> ModelSpec:
    """`price` is for input, cached input and output. `long_prompt` has the input size that
    another set of them starts at."""
    # The Messages API has no seed or penalties, and its current version (2026-10-21) refuses
    # temperature and top_p on every model.
    parameters: tuple[ParameterName, ...] = ("max_output_tokens", "stop")
    steps = [(0, *price), *([long_prompt] if long_prompt else [])]
    prices = tuple(
        Price(
            above_input_tokens=above,
            input=plain,
            cached_input=cached,
            output=output,
            # For the five minutes that a harness asks for.
            cache_write=plain * 1.25,
            cache_write_minimum=cache_minimum,
        )
        for above, plain, cached, output in steps
    )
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
        prices=prices,
        cache_on_request=True,
        characters_per_token=characters_per_token,
    )


def _gpt(
    id: str,
    name: str,
    price: tuple[float, float, float],
    *,
    cache_writes: bool = True,
    efforts: tuple[Effort, ...] = _ALL_EFFORTS,
    default_effort: Effort | None = "medium",
    aliases: tuple[str, ...] = (),
) -> ModelSpec:
    """`price` is for input, cached input and output."""
    plain, cached, output = price
    write = 1.25 if cache_writes else None
    # A long prompt doubles every input rate and adds half to the output rate, for the whole call.
    prices = tuple(
        Price(
            above_input_tokens=above,
            input=plain * more,
            cached_input=cached * more,
            output=output * (1.5 if above else 1),
            cache_write=write and plain * more * write,
            cache_write_minimum=1_024 if write else 0,
        )
        for above, more in ((0, 1), (272_001, 2))
    )
    return ModelSpec(
        provider=Provider.openai,
        id=id,
        aliases=aliases,
        name=name,
        context_window=1_050_000,
        max_input_tokens=922_000,
        max_output_tokens=128_000,
        # They take temperature and top_p only with reasoning off, which a harness cannot ask for.
        parameters=("max_output_tokens", "reasoning_effort"),
        efforts=efforts,
        default_effort=default_effort,
        prices=prices,
        characters_per_token=FOUR_CHARACTERS,
    )


def _gemini(
    id: str,
    name: str,
    *prices: Price,
    efforts: tuple[Effort, ...] = ("low", "medium", "high"),
    default_effort: Effort | None,
    sampling: bool = False,
    retires_on: date | None = None,
) -> ModelSpec:
    # Without `sampling`, Google ignores temperature and top_p and does not say so.
    refused = () if sampling else ("temperature", "top_p")
    return ModelSpec(
        provider=Provider.google_gemini,
        id=id,
        name=name,
        retires_on=retires_on,
        context_window=1_048_576,
        max_output_tokens=65_536,
        parameters=tuple(p for p in _ALL_PARAMETERS if p not in refused),
        efforts=efforts,
        default_effort=default_effort,
        prices=prices,
        characters_per_token=FOUR_CHARACTERS,
    )


def _gemini_4(input: float, cached: float, output: float) -> tuple[Price, Price]:
    """Google starts to charge for keeping input on this date, for every Gemini 4 model."""
    now = Price(input=input, cached_input=cached, output=output)
    writes = {"cache_write": input * 1.25, "cache_write_minimum": 4_096}
    return now, now.model_copy(update={"from_date": date(2027, 1, 12), **writes})


# Gemini 3.6 and 3.8 Flash are at half price until the end of 2026.
_FLASH = (
    Price(input=0.75, cached_input=0.075, output=3.75),
    Price(from_date=date(2027, 1, 1), input=1.50, cached_input=0.15, output=7.50),
)
_UP_TO_XHIGH: tuple[Effort, ...] = ("low", "medium", "high", "xhigh")


MODELS: tuple[ModelSpec, ...] = (
    _claude("claude-opus-5-6", "Claude Opus 5.6", (4, 0.20, 20), default_effort="medium"),
    _claude("claude-sonnet-5-6", "Claude Sonnet 5.6", (2, 0.10, 10), default_effort="medium"),
    _claude(
        "claude-haiku-5-5",
        "Claude Haiku 5.5",
        (0.10, 0.01, 0.50),
        default_effort="medium",
        long_prompt=(100_001, 0.50, 0.05, 2.50),
    ),
    _claude("claude-fable-5-2", "Claude Fable 5.2", (8, 0.20, 40)),
    _claude("claude-mythos-5-2", "Claude Mythos 5.2", (8, 0.20, 40), limited_access=True),
    _claude("claude-opus-5-5", "Claude Opus 5.5", (4, 0.20, 20), default_effort="medium"),
    _claude("claude-sonnet-5-5", "Claude Sonnet 5.5", (2, 0.10, 10)),
    _claude("claude-fable-5-1", "Claude Fable 5.1", (10, 0.25, 50)),
    _claude("claude-mythos-5-1", "Claude Mythos 5.1", (10, 0.25, 50), limited_access=True),
    _claude("claude-fable-5", "Claude Fable 5", (10, 1, 50)),
    _claude("claude-mythos-5", "Claude Mythos 5", (10, 1, 50), limited_access=True),
    _claude("claude-opus-5", "Claude Opus 5", (5, 0.50, 25)),
    _claude("claude-sonnet-5", "Claude Sonnet 5", (2, 0.20, 10), cache_minimum=1_024),
    _claude("claude-opus-4-8", "Claude Opus 4.8", (5, 0.50, 25), cache_minimum=1_024),
    _claude("claude-opus-4-7", "Claude Opus 4.7", (5, 0.50, 25), cache_minimum=2_048),
    _claude(
        "claude-opus-4-6",
        "Claude Opus 4.6",
        (5, 0.50, 25),
        cache_minimum=4_096,
        efforts=("low", "medium", "high", "max"),
        characters_per_token=PREVIOUS_TOKENIZER,
    ),
    _claude(
        "claude-sonnet-4-6",
        "Claude Sonnet 4.6",
        (3, 0.30, 15),
        cache_minimum=1_024,
        efforts=("low", "medium", "high", "max"),
        characters_per_token=PREVIOUS_TOKENIZER,
    ),
    _claude(
        "claude-haiku-4-5",
        "Claude Haiku 4.5",
        (1, 0.10, 5),
        cache_minimum=4_096,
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
        (5, 0.50, 25),
        cache_minimum=4_096,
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
        (3, 0.30, 15),
        cache_minimum=1_024,
        efforts=(),
        adaptive_thinking=False,
        context_window=200_000,
        max_output_tokens=64_000,
        characters_per_token=PREVIOUS_TOKENIZER,
        aliases=("claude-sonnet-4-5-20250929",),
        lifecycle=Lifecycle.retired,
        retires_on=date(2026, 11, 30),
    ),
    # OpenAI does not state a default effort for those with None.
    _gpt("gpt-6.3-astra", "GPT-6.3 Astra", (8, 0.40, 40), default_effort=None),
    _gpt("gpt-6.2-sol", "GPT-6.2 Sol", (2, 0.10, 10), default_effort=None),
    _gpt("gpt-6.1-terra", "GPT-6.1 Terra", (1, 0.05, 5)),
    _gpt("gpt-6-luna", "GPT-6 Luna", (0.10, 0.01, 0.50)),
    _gpt("gpt-6.2-astra", "GPT-6.2 Astra", (8, 0.40, 40), default_effort=None),
    _gpt("gpt-6-astra", "GPT-6 Astra", (10, 1, 50), default_effort=None),
    _gpt("gpt-6.1-sol", "GPT-6.1 Sol", (2, 0.10, 10)),
    _gpt("gpt-6-sol", "GPT-6 Sol", (2, 0.20, 10)),
    _gpt("gpt-5.6-sol", "GPT-5.6 Sol", (5, 0.50, 30), aliases=("gpt-5.6",)),
    _gpt("gpt-5.6-terra", "GPT-5.6 Terra", (2, 0.20, 12)),
    _gpt("gpt-5.6-luna", "GPT-5.6 Luna", (0.20, 0.02, 1.20)),
    _gpt(
        "gpt-5.5",
        "GPT-5.5",
        (5, 0.50, 30),
        cache_writes=False,
        efforts=_UP_TO_XHIGH,
        aliases=("gpt-5.5-2026-04-23",),
    ),
    _gemini("gemini-4-carbon", "Gemini 4 Carbon", *_gemini_4(4, 0.20, 20), default_effort="medium"),
    _gemini(
        "gemini-4-neon",
        "Gemini 4 Neon",
        *_gemini_4(3, 0.15, 15),
        efforts=_UP_TO_XHIGH,
        default_effort="high",
    ),
    _gemini(
        "gemini-4-hydrogen",
        "Gemini 4 Hydrogen",
        *_gemini_4(1.50, 0.075, 7.50),
        efforts=_UP_TO_XHIGH,
        default_effort="high",
    ),
    # Google does not say whether the charge for keeping input will apply to this one.
    _gemini(
        "gemini-helium",
        "Gemini Helium",
        Price(input=1.50, cached_input=0.075, output=7.50),
        efforts=_UP_TO_XHIGH,
        default_effort="high",
    ),
    _gemini("gemini-3.8-flash", "Gemini 3.8 Flash", *_FLASH, default_effort="medium"),
    _gemini("gemini-3.6-flash", "Gemini 3.6 Flash", *_FLASH, default_effort="medium"),
    # Two of these start at “minimal”, which is below anything a harness can choose.
    _gemini(
        "gemini-3.5-flash-lite",
        "Gemini 3.5 Flash-Lite",
        Price(input=0.30, cached_input=0.03, output=2.50),
        default_effort=None,
    ),
    _gemini(
        "gemini-3.1-flash-lite",
        "Gemini 3.1 Flash-Lite",
        Price(input=0.25, cached_input=0.025, output=1.50),
        default_effort=None,
        sampling=True,
        retires_on=date(2027, 5, 7),
    ),
    _gemini(
        "gemini-3.1-pro-preview",
        "Gemini 3.1 Pro preview",
        Price(input=2, cached_input=0.20, output=12),
        Price(above_input_tokens=200_001, input=4, cached_input=0.40, output=18),
        default_effort="high",
        sampling=True,
    ),
    _gemini(
        "gemini-3-flash-preview",
        "Gemini 3 Flash preview",
        Price(input=0.50, cached_input=0.05, output=3),
        default_effort="high",
        sampling=True,
    ),
)

_BY_ID = {(m.provider, name): m for m in MODELS for name in (m.id, *m.aliases)}
# Providers whose models are listed, so an unlisted ID there is worth a second look.
LISTED_PROVIDERS = frozenset(m.provider for m in MODELS)


def find_model(provider: Provider, model: str) -> ModelSpec | None:
    return _BY_ID.get((provider, model))
