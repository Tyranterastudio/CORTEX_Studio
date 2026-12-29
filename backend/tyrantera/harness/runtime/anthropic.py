"""Claude models, through Anthropic's own SDK and with an API key the workspace has stored.

The address is a server setting, and a key only opens for the address it was stored for, so a
harness cannot send a key somewhere else. The engine does the retrying, so that every attempt is
recorded.
"""

from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from typing import Any, cast

import httpx2
from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncAnthropic,
    DefaultAsyncHttpxClient,
    transform_schema,
)
from anthropic.types import Message as ClaudeMessage
from pydantic import JsonValue

from tyrantera.harness.domain.config import JsonObject
from tyrantera.harness.domain.registry import find_model
from tyrantera.harness.runtime.provider import (
    MISSING_START,
    Delta,
    FailureKind,
    Finished,
    Message,
    ModelRequest,
    ProviderError,
    Replay,
    ToolCall,
)
from tyrantera.harness.runtime.toolbox import Keys
from tyrantera.harness.runtime.wire import required_signature

_KEEP = {"type": "ephemeral"}
_REMOVED = "[API key removed]"
# Harmless in a schema, and refused by the newest models when they are not standard.
_NOTES = ("$schema", "$id", "$comment", "title", "examples", "default")


def make_client() -> httpx2.AsyncClient:
    # A redirect would take the prompt and the API key to another server.
    return DefaultAsyncHttpxClient(follow_redirects=False)


class Anthropic:
    """The Claude API with the keys of one workspace."""

    def __init__(self, client: httpx2.AsyncClient, url: str, keys: Keys) -> None:
        self._client = client
        self._url = url
        self._keys = keys

    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        return enforceable(schema) is not None

    async def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        secret = (await required_signature(self._keys, request.binding, self._url)).secret
        claude = AsyncAnthropic(
            api_key=secret,
            base_url=self._url,
            http_client=self._client,
            max_retries=0,
            # A model can think for minutes, so reads are bounded by the harness's time limits.
            timeout=httpx2.Timeout(None, connect=10),
        )
        with _errors(request, secret):
            async with claude.messages.stream(**_body(request)) as stream:
                async for event in stream:
                    if event.type != "content_block_delta":
                        continue
                    if event.delta.type == "text_delta":
                        yield Delta(event.delta.text)
                    elif event.delta.type == "thinking_delta" and event.delta.thinking:
                        yield Delta(event.delta.thinking, thinking=True)
                message = await stream.get_final_message()
        if message.stop_reason is None:
            raise ProviderError(
                FailureKind.provider_unavailable,
                "The Claude API stopped before the answer was complete.",
            )
        yield _finished(request, message)
        _refuse_unusable(request, message)
        for block in message.content:
            if block.type == "tool_use":
                yield ToolCall(block.name, cast(JsonValue, block.input))


def _finished(request: ModelRequest, message: ClaudeMessage) -> Finished:
    used = message.usage
    return Finished(
        input_tokens=used.input_tokens
        + (used.cache_creation_input_tokens or 0)
        + (used.cache_read_input_tokens or 0),
        output_tokens=used.output_tokens,
        cut_off=message.stop_reason in ("max_tokens", "model_context_window_exceeded"),
        replay=Replay(request.binding.id, message.content),
        cached_tokens=used.cache_read_input_tokens or 0,
        cache_write_tokens=used.cache_creation_input_tokens or 0,
    )


def _refuse_unusable(request: ModelRequest, message: ClaudeMessage) -> None:
    """These arrive as a success, but hold no answer that can be used."""
    model = request.binding.model
    if message.stop_reason == "refusal":
        why = message.stop_details.category if message.stop_details else None
        reason = f" The reason given is “{why.replace('_', ' ')}”." if why else ""
        raise ProviderError(FailureKind.declined, f"{model} declined to answer.{reason}")
    if message.stop_reason == "schema_enforcement_failed":
        raise ProviderError(
            FailureKind.provider_unavailable,
            f"{model} could not make its answer fit the schema.",
            answered=True,
        )
    asked = any(block.type == "tool_use" for block in message.content)
    if asked and message.stop_reason != "tool_use":
        # The input may be cut off and still look complete.
        raise ProviderError(
            FailureKind.output_limit,
            f"{model} was cut off while asking for a tool, so nothing was called. Raise the "
            f"output limit, which is {request.max_output_tokens:,} tokens.",
        )


@contextmanager
def _errors(request: ModelRequest, secret: str) -> Iterator[None]:
    try:
        yield
    except APITimeoutError:
        raise ProviderError(
            FailureKind.provider_timeout, "The Claude API took too long to answer."
        ) from None
    except APIConnectionError:
        raise ProviderError(
            FailureKind.network, "The connection to the Claude API failed or broke."
        ) from None
    except APIStatusError as error:
        said = (error.api_message or f"status {error.status_code}").replace(secret, _REMOVED)
        raise _status_error(request, error, f"The Claude API said: {said[:300]}") from None
    except (ValueError, TypeError, RuntimeError, AttributeError, LookupError, AssertionError):
        # The SDK raises these when a stream breaks its own format, such as a tool input that
        # is not JSON, or an answer that is empty.
        raise ProviderError(
            FailureKind.provider_unavailable, "The Claude API sent an answer that cannot be read."
        ) from None


def _status_error(request: ModelRequest, error: APIStatusError, said: str) -> ProviderError:
    # An error in the middle of a stream has the status of a success, so its type decides first.
    status = error.status_code
    match error.type:
        case "authentication_error":
            return ProviderError(
                FailureKind.key_not_usable,
                f"The Claude API refused the key “{request.binding.credential}”. Replace it in "
                "Settings.",
            )
        case "rate_limit_error":
            return ProviderError(FailureKind.rate_limited, said)
        case "not_found_error":
            return ProviderError(FailureKind.model_missing, said)
        case "request_too_large":
            return ProviderError(FailureKind.context_overflow, said)
        case "timeout_error":
            return ProviderError(FailureKind.provider_timeout, said)
        case "overloaded_error" | "api_error":
            return ProviderError(FailureKind.provider_unavailable, said)
    if status == 429:
        return ProviderError(FailureKind.rate_limited, said)
    if status >= 500 or status < 400:
        return ProviderError(FailureKind.provider_unavailable, said)
    return ProviderError(FailureKind.request_refused, said)


def _body(request: ModelRequest) -> dict[str, Any]:
    binding = request.binding
    p = binding.parameters
    for name in ("temperature", "top_p", "seed", "frequency_penalty", "presence_penalty"):
        if getattr(p, name) is not None:
            raise ProviderError(
                FailureKind.request_refused,
                f"The Claude API does not accept {name.replace('_', ' ')}. Clear it.",
            )
    system = "\n\n".join(m.text for m in request.messages if m.role == "system" and m.text)
    body: dict[str, Any] = {
        "model": binding.model,
        "max_tokens": request.max_output_tokens,
        "messages": _conversation(request),
    }
    if system.strip():
        body["system"] = system
        if binding.prompt_cache:
            # The tools come before it, so this keeps them too.
            body["system"] = [{"type": "text", "text": system, "cache_control": _KEEP}]
    if binding.prompt_cache and _goes_on(request):
        body["cache_control"] = _KEEP
    if p.stop:
        body["stop_sequences"] = p.stop
    if request.tools:
        body["tools"] = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                # The toolbox checks every input against the schema, so it need not be held back.
                "eager_input_streaming": True,
            }
            for t in request.tools
        ]
    spec = find_model(binding.provider, binding.model)
    if spec and spec.adaptive_thinking:
        body["thinking"] = {"type": "adaptive", "display": "summarized"}
    output: dict[str, Any] = {}
    if p.reasoning_effort is not None:
        output["effort"] = p.reasoning_effort
    if request.output_schema is not None and (schema := enforceable(request.output_schema)):
        output["format"] = {"type": "json_schema", "schema": schema}
    if output:
        body["output_config"] = output
    return body


def _goes_on(request: ModelRequest) -> bool:
    """Whether more is likely to follow what is sent now. A single question would only be kept, at a
    higher price, and never read back."""
    return bool(request.tools) or any(m.role == "assistant" for m in request.messages)


def _is_own(message: Message, request: ModelRequest) -> bool:
    replay = message.replay
    return replay is not None and replay.binding == request.binding.id and bool(replay.content)


def _conversation(request: ModelRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    waiting: list[str] = []
    for index, message in enumerate(m for m in request.messages if m.role != "system"):
        if index == 0 and message.role != "user":
            # A conversation has to start with its user, and trimming can take that turn away.
            out.append({"role": "user", "content": MISSING_START})
        if message.role == "tool":
            result = {
                "type": "tool_result",
                "tool_use_id": waiting.pop(0),
                "content": message.text or "The tool answered with nothing.",
                "is_error": message.failed,
            }
            # All answers to one response belong in a single message.
            if out[-1]["role"] == "user":
                out[-1]["content"].append(result)
            else:
                out.append({"role": "user", "content": [result]})
        elif _is_own(message, request):
            content: Any = message.replay and message.replay.content
            waiting = [b.id for b in content if b.type == "tool_use"]
            out.append({"role": "assistant", "content": content})
        elif message.calls:
            # Another model asked for these.
            waiting = [f"call_{index}_{n}" for n in range(len(message.calls))]
            blocks: list[dict[str, Any]] = [
                {
                    "type": "tool_use",
                    "id": call_id,
                    "name": call.name,
                    "input": call.arguments if isinstance(call.arguments, dict) else {},
                }
                for call_id, call in zip(waiting, message.calls, strict=True)
            ]
            if message.text.strip():
                blocks.insert(0, {"type": "text", "text": message.text})
            out.append({"role": "assistant", "content": blocks})
        elif message.text.strip():
            out.append({"role": message.role, "content": message.text})
    return out


def enforceable(schema: JsonObject) -> JsonObject | None:
    """The schema in the form Claude can be held to, or None when that would change its meaning.

    Limits such as `minLength` move into descriptions. The engine still checks the full schema.
    """
    if schema.get("type") != "object" or not _keeps_meaning(schema, schema, ()):
        return None
    try:
        return transform_schema(_without_notes(schema))
    except (ValueError, TypeError, AttributeError):
        return None


def _keeps_meaning(node: Any, root: JsonObject, inside: tuple[str, ...]) -> bool:
    if not isinstance(node, dict):
        return False
    if (ref := node.get("$ref")) is not None:
        name = ref.removeprefix("#/$defs/") if isinstance(ref, str) else ""
        definitions = root.get("$defs")
        # A definition that contains itself is not supported.
        return (
            isinstance(definitions, dict)
            and name in definitions
            and name not in inside
            and _keeps_meaning(definitions[name], root, (*inside, name))
        )
    choices = [node[key] for key in ("anyOf", "oneOf", "allOf") if key in node]
    if choices:
        return (
            len(choices) == 1
            and "properties" not in node
            and "items" not in node
            and isinstance(choices[0], list)
            and all(_keeps_meaning(child, root, inside) for child in choices[0])
        )
    kind = node.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    if "object" in kinds:
        properties = node.get("properties")
        if isinstance(node.get("additionalProperties"), dict) or not isinstance(properties, dict):
            # Keys that are not known beforehand would always come back empty.
            return False
        if not set(node.get("required") or []) <= set(properties):
            return False
        return all(_keeps_meaning(child, root, inside) for child in properties.values())
    if "array" in kinds:
        return _keeps_meaning(node.get("items"), root, inside)
    return True


def _without_notes(node: Any, *, names: bool = False) -> Any:
    """Drops annotations. With `names`, the keys are the user's own and all stay."""
    if isinstance(node, list):
        return [_without_notes(child) for child in node]
    if not isinstance(node, dict):
        return node
    return {
        key: child
        if key in ("enum", "const", "required") and not names
        else _without_notes(child, names=not names and key in ("properties", "$defs"))
        for key, child in node.items()
        if names or key not in _NOTES
    }
