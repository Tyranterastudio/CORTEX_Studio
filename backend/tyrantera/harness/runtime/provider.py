"""What the engine needs from a model provider. Each adapter translates to and from this."""

import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import JsonValue

from tyrantera.harness.domain.config import JsonObject, ModelBinding, RetryableError

# Some providers want a conversation to start with its user, and trimming can take that turn away.
MISSING_START = "[The start of this conversation was left out.]"


class FailureKind(StrEnum):
    # The first four are the errors a harness can choose to retry.
    rate_limited = "rate_limited"
    provider_timeout = "provider_timeout"
    provider_unavailable = "provider_unavailable"
    network = "network"
    model_missing = "model_missing"
    request_refused = "request_refused"
    context_overflow = "context_overflow"
    key_not_usable = "key_not_usable"
    declined = "declined"
    output_limit = "output_limit"
    # The model was not called, because it kept failing. See `circuit.py`.
    circuit_open = "circuit_open"


_UNWELL = frozenset(
    {FailureKind.provider_unavailable, FailureKind.provider_timeout, FailureKind.network}
)


class ProviderError(Exception):
    """A failed model call. The message is shown to people, so it says what to do.

    `answered` is for when the provider did its part, and what it sent cannot be used. `final` is
    for when another attempt is known to be pointless, whatever the harness says.
    """

    def __init__(
        self, kind: FailureKind, message: str, *, answered: bool = False, final: bool = False
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = readable(message)
        # Whether this says that the provider itself is not well.
        self.unwell = kind in _UNWELL and not answered
        self._final = final

    def retryable(self, retry_on: list[RetryableError]) -> bool:
        return not self._final and self.kind.value in {r.value for r in retry_on}


@dataclass(frozen=True)
class ToolCall:
    """What a model asked for. Nothing in it can be trusted until it has been checked."""

    name: str
    arguments: JsonValue


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: JsonObject


@dataclass(frozen=True)
class Replay:
    """A response in the provider's own form, for sending back to the model that wrote it.

    Some providers sign parts of a response and refuse it when it comes back changed. It is only
    valid for the same binding, whose requests hold everything that came before it.
    """

    binding: str
    content: object


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    text: str
    # Set on an assistant message that asked for tools.
    calls: tuple[ToolCall, ...] = ()
    # Set on a tool message: which tool this is the answer of.
    tool: str | None = None
    # Set on a tool message whose call was refused, declined or did not work.
    failed: bool = False
    # Set on an assistant message whose provider wants it back unchanged.
    replay: Replay | None = None


@dataclass(frozen=True)
class ModelRequest:
    binding: ModelBinding
    messages: list[Message]
    max_output_tokens: int
    estimated_input_tokens: int
    output_schema: JsonObject | None
    tools: tuple[ToolSpec, ...] = ()


@dataclass(frozen=True)
class Delta:
    text: str
    thinking: bool = False


@dataclass(frozen=True)
class Finished:
    """Token counts are the provider's own, or None when it did not report them."""

    input_tokens: int | None
    output_tokens: int | None
    cut_off: bool
    replay: Replay | None = None
    # The parts of the input that were read from the provider's cache, and written to it.
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None


def readable(text: str) -> str:
    """JSON can carry half of a character, which can be neither sent on nor stored."""
    return re.sub("[\ud800-\udfff]", "\N{REPLACEMENT CHARACTER}", text)


def sound(part: Delta | ToolCall | Finished, model: str) -> Delta | ToolCall | Finished:
    """What an adapter passed on, or an error when the provider sent something else in its place."""
    match part:
        case Delta(text=str()):
            return replace(part, text=readable(part.text))
        case ToolCall(name=str()):
            arguments = json.loads(readable(json.dumps(part.arguments, ensure_ascii=False)))
            return ToolCall(readable(part.name), arguments)
        case Finished():
            counts = part.input_tokens, part.output_tokens, part.cached_tokens
            if all(n is None or isinstance(n, int) for n in (*counts, part.cache_write_tokens)):
                return part
    raise ProviderError(
        FailureKind.provider_unavailable, f"{model} sent an answer that cannot be read."
    )


class Provider(Protocol):
    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        """Whether it can make a model answer in this shape. If not, the model is only told it."""
        ...

    def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        """Yield text and tool calls as they arrive, then one `Finished`. Raises `ProviderError`."""
        ...
