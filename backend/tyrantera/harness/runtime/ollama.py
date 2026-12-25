"""Ollama: models running on the machine this server points at.

The address is a server setting, never part of a harness, so a harness cannot make the server call
somewhere else.
"""

import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from pydantic import BaseModel

from tyrantera.harness.domain.config import JsonObject
from tyrantera.harness.runtime.provider import (
    Delta,
    FailureKind,
    Finished,
    Message,
    ModelRequest,
    ProviderError,
    ToolCall,
)

_SMALLEST_CONTEXT = 4_096


class LocalModel(BaseModel):
    id: str
    parameter_size: str
    quantization: str
    size_bytes: int


def make_client(url: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=url,
        # Loading a model can take minutes, so reads are bounded by the harness's own time limits.
        timeout=httpx.Timeout(None, connect=5),
        # A proxy for the internet must not be asked for a local address.
        trust_env=False,
    )


class Ollama:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def models(self) -> list[LocalModel]:
        async with self._errors():
            response = await self._client.get("/api/tags", timeout=5)
            _raise_for_status(response)
            found = response.json().get("models") or []
            return [
                LocalModel(
                    id=m["name"],
                    parameter_size=(m.get("details") or {}).get("parameter_size") or "",
                    quantization=(m.get("details") or {}).get("quantization_level") or "",
                    size_bytes=m.get("size") or 0,
                )
                for m in found
            ]

    def holds_to(self, schema: JsonObject, *, with_tools: bool) -> bool:
        # A model held to a schema here cannot ask for a tool.
        return not with_tools

    async def stream(self, request: ModelRequest) -> AsyncGenerator[Delta | ToolCall | Finished]:
        async with self._errors():
            body = _body(request, await self._context_size(request))
            async with self._client.stream("POST", "/api/chat", json=body) as response:
                if response.is_error:
                    await response.aread()
                    _raise_for_status(response)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if "error" in part:
                        raise ProviderError(
                            FailureKind.provider_unavailable, _said(str(part["error"]))
                        )
                    message = part.get("message") or {}
                    if message.get("thinking"):
                        yield Delta(message["thinking"], thinking=True)
                    if message.get("content"):
                        yield Delta(message["content"])
                    for call in message.get("tool_calls") or []:
                        function = call["function"]
                        yield ToolCall(str(function["name"]), function.get("arguments") or {})
                    if part.get("done"):
                        yield Finished(
                            input_tokens=part.get("prompt_eval_count"),
                            output_tokens=part.get("eval_count"),
                            cut_off=part.get("done_reason") == "length",
                        )
                        return
            raise ProviderError(
                FailureKind.provider_unavailable, "Ollama stopped before the answer was complete."
            )

    async def _context_size(self, request: ModelRequest) -> int:
        """How much context to ask for.

        Ollama silently drops the start of a prompt that is longer than the context it loaded, so
        the size is always sent. It grows in doublings, since each new size reloads the model.
        """
        model = request.binding.model
        response = await self._client.post("/api/show", json={"model": model}, timeout=30)
        _raise_for_status(response)
        info: dict[str, Any] = response.json().get("model_info") or {}
        longest = info.get(f"{info.get('general.architecture')}.context_length")
        needed = request.estimated_input_tokens + request.max_output_tokens
        size = _SMALLEST_CONTEXT
        while size < needed:
            size *= 2
        if not isinstance(longest, int):
            return size
        if needed > longest:
            raise ProviderError(
                FailureKind.context_overflow,
                f"{model} holds {longest:,} tokens, and this run needs about {needed:,} "
                f"with {request.max_output_tokens:,} kept for output. Shorten the prompt or lower "
                "the output limit.",
            )
        return min(size, longest)

    @asynccontextmanager
    async def _errors(self) -> AsyncIterator[None]:
        try:
            yield
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ProviderError(
                FailureKind.network,
                f"Ollama is not answering at {self._client.base_url}. Check that it is running.",
            ) from None
        except httpx.TimeoutException:
            raise ProviderError(
                FailureKind.provider_timeout, "Ollama took too long to answer."
            ) from None
        except httpx.HTTPError:
            raise ProviderError(FailureKind.network, "The connection to Ollama broke.") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError(
                FailureKind.provider_unavailable, "Ollama sent an answer that cannot be read."
            ) from None


def _body(request: ModelRequest, context_size: int) -> dict[str, Any]:
    p = request.binding.parameters
    options = {
        "num_ctx": context_size,
        "num_predict": request.max_output_tokens,
        "temperature": p.temperature,
        "top_p": p.top_p,
        "seed": p.seed,
        "stop": p.stop or None,
        "frequency_penalty": p.frequency_penalty,
        "presence_penalty": p.presence_penalty,
    }
    body: dict[str, Any] = {
        "model": request.binding.model,
        "messages": [_message(m) for m in request.messages],
        "stream": True,
        "options": {name: value for name, value in options.items() if value is not None},
    }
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
    if request.output_schema is not None:
        body["format"] = request.output_schema
    if p.reasoning_effort is not None:
        body["think"] = p.reasoning_effort
    return body


def _message(message: Message) -> dict[str, Any]:
    out: dict[str, Any] = {"role": message.role, "content": message.text}
    if message.calls:
        out["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.arguments}} for c in message.calls
        ]
    if message.tool is not None:
        out["tool_name"] = message.tool
    return out


def _said(message: str) -> str:
    return f"Ollama said: {message[:300]}"


def _raise_for_status(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        message = str(response.json()["error"])
    except (ValueError, KeyError, TypeError):
        message = f"status {response.status_code}"
    kind = FailureKind.request_refused
    if response.status_code == 404:
        kind = FailureKind.model_missing
    elif response.status_code == 429:
        kind = FailureKind.rate_limited
    elif response.status_code >= 500:
        kind = FailureKind.provider_unavailable
    raise ProviderError(kind, _said(message))
