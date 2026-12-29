"""OpenAI, Azure, and every server that speaks OpenAI's Chat Completions API.

OpenAI's newest models only use tools through its Responses API, so that is what OpenAI and Azure
are asked with. Other servers mostly speak the older Chat Completions, so everything else gets that.
"""

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from pydantic import JsonValue

from tyrantera.harness.domain.config import JsonObject, ModelBinding
from tyrantera.harness.domain.config import Provider as ProviderName
from tyrantera.harness.domain.registry import API_LIMITS
from tyrantera.harness.runtime.fitting import fit
from tyrantera.harness.runtime.http_tool import Signature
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
from tyrantera.harness.runtime.wire import (
    Call,
    Wire,
    failure,
    required_signature,
    signature,
    unreadable,
)

_KEYWORDS = frozenset(
    {
        *("type", "properties", "required", "additionalProperties", "items", "enum", "const"),
        *("anyOf", "$ref", "$defs", "description", "minimum", "maximum", "exclusiveMinimum"),
        *("exclusiveMaximum", "multipleOf", "minItems", "maxItems"),
    }
)
_NOTHING = "The tool answered with nothing."


def strict(schema: JsonObject) -> JsonObject | None:
    return fit(schema, _KEYWORDS, all_required=True)


class Responses:
    """The Responses API, with the keys of one workspace."""

    def __init__(self, wire: Wire, url: str | None, keys: Keys) -> None:
        """`url` is OpenAI's, from the server's settings. Without one, each harness gives its own
        Azure address."""
        self._wire = wire
        self._url = url
        self._keys = keys

    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        return strict(schema) is not None

    async def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        binding = request.binding
        base = self._url or azure_base(binding.base_url or "")
        signed = await required_signature(self._keys, binding, base)
        if self._url:
            sent = Signature("Authorization", "Bearer", signed.secret)
        else:
            sent = Signature("api-key", "", signed.secret)
        call = Call(
            service="OpenAI" if self._url else "Azure",
            url=f"{base.rstrip('/')}/responses",
            body=_responses_body(request),
            signature=sent,
            credential=binding.credential,
            trusted=self._url is not None,
        )
        items: list[dict[str, Any]] = []
        async for event in self._wire.events(call):
            match event.get("type"):
                case "response.output_text.delta":
                    yield Delta(str(event.get("delta") or ""))
                case "response.output_item.done":
                    items.append(event.get("item") or {})
                case "error":
                    raise failure(call, event)
                case "response.failed":
                    raise failure(call, (event.get("response") or {}).get("error"))
                case "response.completed" | "response.incomplete":
                    try:
                        # A finished item is complete here, and may not be in the last event.
                        response = {**event["response"], "output": items}
                        finished, calls = _read_response(request, response)
                    except (KeyError, TypeError, AttributeError):
                        raise unreadable(call) from None
                    yield finished
                    _refuse_unusable(request, response, bool(calls))
                    for tool_call in calls:
                        yield tool_call
                    return
        raise ProviderError(
            FailureKind.provider_unavailable,
            f"{call.service} stopped before the answer was complete.",
        )


def azure_base(url: str) -> str:
    """A resource's own address is enough, because its API is always in the same place."""
    try:
        path = httpx.URL(url).path
    except httpx.InvalidURL:
        return url
    return f"{url.rstrip('/')}/openai/v1" if path in ("", "/") else url


def _refuse_unsupported(binding: ModelBinding, service: str) -> None:
    accepted = API_LIMITS[binding.provider].parameters
    for name, value in binding.parameters.model_dump().items():
        if value is not None and value != [] and name not in accepted:
            raise ProviderError(
                FailureKind.request_refused,
                f"{service} does not accept {name.replace('_', ' ')}. Clear it.",
            )


def _responses_body(request: ModelRequest) -> dict[str, Any]:
    binding = request.binding
    p = binding.parameters
    _refuse_unsupported(binding, "The Responses API")
    body: dict[str, Any] = {
        "model": binding.model,
        "input": _items(request),
        "max_output_tokens": request.max_output_tokens,
        "stream": True,
        # Otherwise the provider keeps every conversation for a month.
        "store": False,
    }
    if system := _system(request):
        body["instructions"] = system
    if p.temperature is not None:
        body["temperature"] = p.temperature
    if p.top_p is not None:
        body["top_p"] = p.top_p
    if p.reasoning_effort is not None:
        body["reasoning"] = {"effort": p.reasoning_effort}
    if request.tools:
        body["tools"] = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
                # The toolbox checks every input against the schema as it was written.
                "strict": False,
            }
            for t in request.tools
        ]
    if request.output_schema is not None and (schema := strict(request.output_schema)):
        shape = {"type": "json_schema", "name": "response", "schema": schema, "strict": True}
        body["text"] = {"format": shape}
    return body


def _system(request: ModelRequest) -> str:
    return "\n\n".join(m.text for m in request.messages if m.role == "system" and m.text).strip()


def _own(message: Message, request: ModelRequest) -> Any:
    """What this model sent before in its own form, if it was this one that sent it."""
    replay = message.replay
    return replay.content if replay and replay.binding == request.binding.id else None


def _items(request: ModelRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    waiting: list[str] = []
    for index, message in enumerate(request.messages):
        if message.role == "system":
            continue
        if message.role == "tool":
            text = message.text or _NOTHING
            out.append({"type": "function_call_output", "call_id": waiting.pop(0), "output": text})
        elif own := _own(message, request):
            waiting = [item["call_id"] for item in own if item.get("type") == "function_call"]
            out += own
        else:
            if message.text.strip():
                out.append({"role": message.role, "content": message.text})
            waiting = [f"call_{index}_{n}" for n in range(len(message.calls))]
            out += [
                {
                    "type": "function_call",
                    "call_id": call_id,
                    "name": call.name,
                    "arguments": _written(call.arguments),
                }
                for call_id, call in zip(waiting, message.calls, strict=True)
            ]
    return out


def _read_response(
    request: ModelRequest, response: dict[str, Any]
) -> tuple[Finished, list[ToolCall]]:
    usage = response.get("usage") or {}
    details = usage.get("input_tokens_details") or {}
    output = response["output"]
    calls = [
        ToolCall(str(item["name"]), _arguments(item["arguments"]))
        for item in output
        if item["type"] == "function_call"
    ]
    finished = Finished(
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        cut_off=(response.get("incomplete_details") or {}).get("reason") == "max_output_tokens",
        replay=Replay(request.binding.id, output) if output else None,
        cached_tokens=details.get("cached_tokens"),
        cache_write_tokens=details.get("cache_write_tokens"),
    )
    return finished, calls


def _refuse_unusable(request: ModelRequest, response: dict[str, Any], asked: bool) -> None:
    """These arrive as a success, but hold no answer that can be used."""
    model = request.binding.model
    contents = [c for item in response["output"] for c in item.get("content") or []]
    refused = any(isinstance(c, dict) and c.get("type") == "refusal" for c in contents)
    why = (response.get("incomplete_details") or {}).get("reason")
    if refused or why == "content_filter":
        raise ProviderError(FailureKind.declined, f"{model} declined to answer.")
    if why is not None and asked:
        raise cut_off_asking(request)
    if response.get("status") == "incomplete" and why != "max_output_tokens":
        raise ProviderError(
            FailureKind.provider_unavailable,
            f"{model} stopped before its answer was complete.",
            answered=True,
        )


def cut_off_asking(request: ModelRequest) -> ProviderError:
    # The input may be cut off and still look complete.
    return ProviderError(
        FailureKind.output_limit,
        f"{request.binding.model} was cut off while asking for a tool, so nothing was called. "
        f"Raise the output limit, which is {request.max_output_tokens:,} tokens.",
    )


def _written(arguments: JsonValue) -> str:
    return arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)


def _arguments(text: Any) -> JsonValue:
    """What the model wrote. Text that is not JSON stays text, which the toolbox then refuses."""
    if not isinstance(text, str):
        return text  # type: ignore[no-any-return]
    if not text.strip():
        return {}
    try:
        return json.loads(text)  # type: ignore[no-any-return]
    except ValueError:
        return text


class ChatCompletions:
    """Any server that speaks Chat Completions, at the address a harness gives."""

    def __init__(self, wire: Wire, keys: Keys) -> None:
        self._wire = wire
        self._keys = keys

    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        # Many of these servers cannot do both at once.
        return not with_tools and strict(schema) is not None

    async def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        binding = request.binding
        base = binding.base_url or ""
        call = Call(
            service=_host(base),
            url=f"{base.rstrip('/')}/chat/completions",
            body=_chat_body(request),
            signature=await signature(self._keys, binding, base),
            credential=binding.credential,
        )
        answer = _ChatAnswer()
        async for event in self._wire.events(call):
            try:
                deltas = answer.add(event)
            except (KeyError, TypeError, AttributeError, IndexError):
                raise unreadable(call) from None
            for delta in deltas:
                yield delta
        if answer.finish_reason is None:
            raise ProviderError(
                FailureKind.provider_unavailable,
                f"{call.service} stopped before the answer was complete.",
            )
        yield answer.finished(binding)
        if answer.finish_reason == "content_filter" or (answer.refused and not answer.text):
            raise ProviderError(FailureKind.declined, f"{binding.model} declined to answer.")
        if answer.calls and answer.finish_reason == "length":
            raise cut_off_asking(request)
        for _, name, arguments in answer.calls.values():
            yield ToolCall(name, _arguments(arguments))


def _host(url: str) -> str:
    try:
        return httpx.URL(url).netloc.decode() or ProviderName.openai_compatible.value
    except httpx.InvalidURL:
        return ProviderName.openai_compatible.value


def _chat_body(request: ModelRequest) -> dict[str, Any]:
    binding = request.binding
    p = binding.parameters
    body: dict[str, Any] = {
        "model": binding.model,
        "messages": _chat_messages(request),
        "stream": True,
        "stream_options": {"include_usage": True},
        # The newer name is not known everywhere. This one is.
        "max_tokens": request.max_output_tokens,
    }
    optional = {
        "temperature": p.temperature,
        "top_p": p.top_p,
        "stop": p.stop or None,
        "seed": p.seed,
        "frequency_penalty": p.frequency_penalty,
        "presence_penalty": p.presence_penalty,
        "reasoning_effort": p.reasoning_effort,
    }
    body.update({name: value for name, value in optional.items() if value is not None})
    if request.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                },
            }
            for t in request.tools
        ]
    if request.output_schema is not None and (schema := strict(request.output_schema)):
        shape = {"name": "response", "schema": schema, "strict": True}
        body["response_format"] = {"type": "json_schema", "json_schema": shape}
    return body


def _chat_messages(request: ModelRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    waiting: list[str] = []
    if system := _system(request):
        out.append({"role": "system", "content": system})
    turns = [m for m in request.messages if m.role != "system"]
    if turns and turns[0].role != "user":
        out.append({"role": "user", "content": MISSING_START})
    for index, message in enumerate(turns):
        if message.role == "tool":
            text = message.text or _NOTHING
            out.append({"role": "tool", "tool_call_id": waiting.pop(0), "content": text})
        elif message.calls:
            own = _own(message, request)
            if own is None:
                own = {
                    "role": "assistant",
                    "content": message.text or None,
                    "tool_calls": [
                        _chat_call(f"call_{index}_{n}", call.name, _written(call.arguments))
                        for n, call in enumerate(message.calls)
                    ],
                }
            waiting = [call["id"] for call in own["tool_calls"]]
            out.append(own)
        elif message.text.strip():
            out.append({"role": message.role, "content": message.text})
    return out


def _chat_call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    function = {"name": name, "arguments": arguments or "{}"}
    return {"id": call_id, "type": "function", "function": function}


class _ChatAnswer:
    """Puts an answer back together from its pieces."""

    def __init__(self) -> None:
        self.text = ""
        self.refused = False
        self.finish_reason: str | None = None
        self.calls: dict[int, tuple[str, str, str]] = {}
        self._reasoning = ""
        self._usage: dict[str, Any] = {}

    def add(self, event: dict[str, Any]) -> list[Delta]:
        self._usage = event.get("usage") or self._usage
        if not event.get("choices"):
            return []
        choice = event["choices"][0]
        self.finish_reason = choice.get("finish_reason") or self.finish_reason
        delta = choice.get("delta") or {}
        out = []
        # Not part of OpenAI's API, but this is where other servers put it.
        thought = delta.get("reasoning_content")
        self._reasoning += thought or ""
        if thought := thought or delta.get("reasoning"):
            out.append(Delta(str(thought), thinking=True))
        if text := delta.get("content"):
            self.text += text
            out.append(Delta(text))
        self.refused = self.refused or bool(delta.get("refusal"))
        for position, part in enumerate(delta.get("tool_calls") or []):
            index = part.get("index", position)
            function = part.get("function") or {}
            call_id, name, arguments = self.calls.get(index, ("", "", ""))
            piece = function.get("arguments") or ""
            self.calls[index] = (
                call_id or part.get("id") or f"call_{index}",
                name or function.get("name") or "",
                arguments + (piece if isinstance(piece, str) else json.dumps(piece)),
            )
        return out

    def finished(self, binding: ModelBinding) -> Finished:
        replay = None
        if self.calls:
            message: dict[str, Any] = {
                "role": "assistant",
                "content": self.text or None,
                "tool_calls": [_chat_call(*call) for call in self.calls.values()],
            }
            if self._reasoning:
                # Servers that send this refuse the next request when it is missing.
                message["reasoning_content"] = self._reasoning
            replay = Replay(binding.id, message)
        return Finished(
            input_tokens=self._usage.get("prompt_tokens"),
            output_tokens=self._usage.get("completion_tokens"),
            cut_off=self.finish_reason == "length",
            replay=replay,
        )
