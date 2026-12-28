"""Google's Gemini models, through the Gemini API and with an API key the workspace has stored."""

from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import quote

from tyrantera.harness.domain.config import JsonObject
from tyrantera.harness.runtime.fitting import fit
from tyrantera.harness.runtime.http_tool import Signature
from tyrantera.harness.runtime.openai import cut_off_asking
from tyrantera.harness.runtime.provider import (
    MISSING_START,
    Delta,
    FailureKind,
    Finished,
    ModelRequest,
    ProviderError,
    Replay,
    ToolCall,
)
from tyrantera.harness.runtime.toolbox import Keys
from tyrantera.harness.runtime.wire import Call, Wire, required_signature, unreadable

_KEYWORDS = frozenset(
    {
        *("type", "properties", "required", "additionalProperties", "items", "enum", "anyOf"),
        *("oneOf", "prefixItems", "$ref", "$defs", "description", "format", "minimum"),
        *("maximum", "minItems", "maxItems"),
    }
)
# Newer models refuse a call without the signature of whoever made it. Google documents this value
# for calls that another model made.
_NOT_SIGNED = "skip_thought_signature_validator"
_DECLINED = frozenset(
    {
        *("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "LANGUAGE"),
        "MODEL_ARMOR",
    }
)


def enforceable(schema: JsonObject) -> JsonObject | None:
    return fit(schema, _KEYWORDS, all_required=False)


class Gemini:
    """The Gemini API with the keys of one workspace."""

    def __init__(self, wire: Wire, url: str, keys: Keys) -> None:
        self._wire = wire
        self._url = url
        self._keys = keys

    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        # Older models cannot do both at once.
        return not with_tools and enforceable(schema) is not None

    async def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        binding = request.binding
        signed = await required_signature(self._keys, binding, self._url)
        model = quote(binding.model.removeprefix("models/"), safe="")
        call = Call(
            service="The Gemini API",
            url=f"{self._url.rstrip('/')}/v1beta/models/{model}:streamGenerateContent?alt=sse",
            body=_body(request),
            signature=Signature("x-goog-api-key", "", signed.secret),
            credential=binding.credential,
            trusted=True,
        )
        parts: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        reason: str | None = None
        async for event in self._wire.events(call):
            try:
                usage = event.get("usageMetadata") or usage
                if blocked := (event.get("promptFeedback") or {}).get("blockReason"):
                    raise ProviderError(
                        FailureKind.declined,
                        f"{binding.model} declined to answer. The reason given is "
                        f"“{_plain(blocked)}”.",
                    )
                if not event.get("candidates"):
                    continue
                candidate = event["candidates"][0]
                reason = candidate.get("finishReason") or reason
                arrived = (candidate.get("content") or {}).get("parts") or []
                deltas = [
                    Delta(p["text"], thinking=bool(p.get("thought")))
                    for p in arrived
                    if p.get("text")
                ]
                parts += arrived
            except (KeyError, TypeError, AttributeError, IndexError):
                raise unreadable(call) from None
            for delta in deltas:
                yield delta
        if reason is None:
            raise ProviderError(
                FailureKind.provider_unavailable,
                "The Gemini API stopped before the answer was complete.",
            )
        yield _finished(request, parts, usage, reason)
        asked = [p["functionCall"] for p in parts if isinstance(p.get("functionCall"), dict)]
        if reason in _DECLINED:
            raise ProviderError(
                FailureKind.declined,
                f"{binding.model} declined to answer. The reason given is “{_plain(reason)}”.",
            )
        if asked and reason == "MAX_TOKENS":
            raise cut_off_asking(request)
        if reason not in ("STOP", "MAX_TOKENS"):
            raise ProviderError(
                FailureKind.provider_unavailable,
                f"{binding.model} stopped without a usable answer: {_plain(reason)}.",
                answered=True,
            )
        for function in asked:
            yield ToolCall(str(function.get("name") or ""), function.get("args") or {})


def _plain(reason: Any) -> str:
    return str(reason).replace("_", " ").lower()


def _finished(
    request: ModelRequest, parts: list[dict[str, Any]], usage: dict[str, Any], reason: str
) -> Finished:
    written = [usage.get("candidatesTokenCount"), usage.get("thoughtsTokenCount")]
    counted = [n for n in written if isinstance(n, int)]
    return Finished(
        input_tokens=usage.get("promptTokenCount"),
        # Thinking is billed as output, and counted apart.
        output_tokens=sum(counted) if counted else None,
        cut_off=reason == "MAX_TOKENS",
        replay=Replay(request.binding.id, parts) if parts else None,
        # It does not report how much it wrote.
        cached_tokens=usage.get("cachedContentTokenCount"),
    )


def _body(request: ModelRequest) -> dict[str, Any]:
    p = request.binding.parameters
    options: dict[str, Any] = {
        "maxOutputTokens": request.max_output_tokens,
        "temperature": p.temperature,
        "topP": p.top_p,
        "stopSequences": p.stop or None,
        "seed": p.seed,
        "frequencyPenalty": p.frequency_penalty,
        "presencePenalty": p.presence_penalty,
    }
    if p.reasoning_effort == "max":
        raise ProviderError(
            FailureKind.request_refused,
            "The Gemini API has no “maximum” reasoning effort. Choose a lower one.",
        )
    if p.reasoning_effort is not None:
        options["thinkingConfig"] = {
            "thinkingLevel": p.reasoning_effort.upper(),
            "includeThoughts": True,
        }
    if request.output_schema is not None and (schema := enforceable(request.output_schema)):
        options["responseMimeType"] = "application/json"
        options["responseJsonSchema"] = schema
    body: dict[str, Any] = {
        "contents": _contents(request),
        "generationConfig": {name: value for name, value in options.items() if value is not None},
        "store": False,
    }
    system = "\n\n".join(m.text for m in request.messages if m.role == "system" and m.text)
    if system.strip():
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if request.tools:
        functions = [
            {"name": t.name, "description": t.description, "parametersJsonSchema": t.input_schema}
            for t in request.tools
        ]
        body["tools"] = [{"functionDeclarations": functions}]
    return body


def _contents(request: ModelRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    waiting: list[str | None] = []

    def add(role: str, parts: list[dict[str, Any]]) -> None:
        # Turns alternate, and all answers to one response belong in a single turn.
        if out and out[-1]["role"] == role == "user":
            out[-1]["parts"].extend(parts)
        else:
            if not out and role != "user":
                out.append({"role": "user", "parts": [{"text": MISSING_START}]})
            out.append({"role": role, "parts": list(parts)})

    for index, message in enumerate(request.messages):
        if message.role == "system":
            continue
        if message.role == "tool":
            answer: dict[str, Any] = {
                "name": message.tool,
                "response": {"error" if message.failed else "result": message.text},
            }
            if (call_id := waiting.pop(0)) is not None:
                answer["id"] = call_id
            add("user", [{"functionResponse": answer}])
            continue
        replay = message.replay
        if replay and replay.binding == request.binding.id and isinstance(replay.content, list):
            parts = replay.content
            waiting = [p["functionCall"].get("id") for p in parts if p.get("functionCall")]
            add("model", parts)
            continue
        parts = [{"text": message.text}] if message.text.strip() else []
        waiting = []
        for n, call in enumerate(message.calls):
            call_id = f"call_{index}_{n}"
            arguments = call.arguments if isinstance(call.arguments, dict) else {}
            part: dict[str, Any] = {
                "functionCall": {"id": call_id, "name": call.name, "args": arguments}
            }
            if n == 0:
                part["thoughtSignature"] = _NOT_SIGNED
            waiting.append(call_id)
            parts.append(part)
        if parts:
            add("user" if message.role == "user" else "model", parts)
    return out
