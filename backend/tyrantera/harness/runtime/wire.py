"""Asks a model server over HTTP, and reads the events it streams back.

The adapters share this. It decides where a connection may go, keeps API keys out of messages, and
turns every kind of failure into a `ProviderError`. It never retries: the engine does, so that every
attempt is recorded.
"""

import json
import ssl
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from tyrantera.harness.domain.config import ModelBinding
from tyrantera.harness.runtime.http_tool import Signature, ToolError, without_secret
from tyrantera.harness.runtime.network import (
    AddressNotFound,
    Network,
    PrivateAddress,
    host_and_port,
    origin_of,
    parse_url,
)
from tyrantera.harness.runtime.provider import FailureKind, ProviderError
from tyrantera.harness.runtime.toolbox import Keys

MAX_STREAM_BYTES = 32_000_000
_MAX_ERROR_BYTES = 64_000

# What providers call their errors, in the status, the code or the type. These say more than the
# HTTP status does: a wrong Gemini key is a 400, and an empty OpenAI account is a 429.
_KINDS = {
    "api_key_invalid": FailureKind.key_not_usable,
    "invalid_api_key": FailureKind.key_not_usable,
    "authentication_error": FailureKind.key_not_usable,
    "unauthenticated": FailureKind.key_not_usable,
    "permission_denied": FailureKind.key_not_usable,
    "insufficient_quota": FailureKind.key_not_usable,
    "context_length_exceeded": FailureKind.context_overflow,
    "model_not_found": FailureKind.model_missing,
    "deploymentnotfound": FailureKind.model_missing,
    "content_filter": FailureKind.declined,
    "rate_limit_exceeded": FailureKind.rate_limited,
    "resource_exhausted": FailureKind.rate_limited,
    "deadline_exceeded": FailureKind.provider_timeout,
    "server_error": FailureKind.provider_unavailable,
}
_STATUSES = {
    401: FailureKind.key_not_usable,
    403: FailureKind.key_not_usable,
    404: FailureKind.model_missing,
    408: FailureKind.provider_timeout,
    413: FailureKind.context_overflow,
    429: FailureKind.rate_limited,
    504: FailureKind.provider_timeout,
}


@dataclass(frozen=True)
class Call:
    service: str  # As messages name it, such as “OpenAI”.
    url: str
    body: Mapping[str, Any]
    signature: Signature | None = None
    credential: str | None = None
    # An address from a harness is checked. One from the server's own settings is trusted.
    trusted: bool = False


async def signature(keys: Keys, binding: ModelBinding, url: str) -> Signature | None:
    """The key the binding names, if it is stored for this server."""
    if binding.credential is None:
        return None
    try:
        return await keys(binding.credential)(origin_of(httpx.URL(url)))
    except ToolError as error:
        raise ProviderError(FailureKind.key_not_usable, error.message) from None


async def required_signature(keys: Keys, binding: ModelBinding, url: str) -> Signature:
    found = await signature(keys, binding, url)
    if found is None:
        raise ProviderError(FailureKind.key_not_usable, f"{binding.model} has no API key to use.")
    return found


class Wire:
    def __init__(self, network: Network, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._network = network
        self._transport = transport
        self._tls = ssl.create_default_context()

    async def events(self, call: Call) -> AsyncGenerator[dict[str, Any]]:
        """Send the request, and yield each event of the answer as JSON."""
        try:
            url = parse_url(call.url)
        except httpx.InvalidURL:
            raise ProviderError(
                FailureKind.request_refused, f"The address of {call.service} is not a web address."
            ) from None
        headers = {
            "Host": url.netloc.decode(),
            "Accept": "text/event-stream",
            # What arrives is counted before it is unpacked, so nothing packed is accepted.
            "Accept-Encoding": "identity",
            "User-Agent": "Tyrantera",
        }
        if call.signature:
            value = f"{call.signature.scheme} {call.signature.secret}".strip()
            headers[call.signature.header] = value
        host = url.host
        target = url if call.trusted else url.copy_with(host=await self._checked(call, url))
        # One client per call: a kept connection is found again by address alone, and two servers
        # behind one address must never share it.
        async with httpx.AsyncClient(
            verify=self._tls,
            follow_redirects=False,
            trust_env=call.trusted,
            transport=self._transport,
            # A model can think for minutes, so reads are bounded by the harness's time limits.
            timeout=httpx.Timeout(None, connect=10),
        ) as client:
            request = client.build_request(
                "POST",
                target,
                headers=headers,
                json=call.body,
                extensions={"sni_hostname": host},
            )
            try:
                response = await client.send(request, stream=True)
                try:
                    if response.is_error:
                        raise await _refusal(call, response)
                    if response.is_redirect:
                        raise ProviderError(
                            FailureKind.request_refused,
                            f"{call.service} answered with a redirect, which is not followed. "
                            "Check its address.",
                        )
                    async for data in _data(response):
                        event = _json(call, data)
                        if event.get("error"):
                            raise failure(call, event["error"])
                        yield event
                finally:
                    await response.aclose()
            except httpx.TimeoutException:
                raise ProviderError(
                    FailureKind.provider_timeout, f"{call.service} took too long to answer."
                ) from None
            except httpx.HTTPError:
                raise ProviderError(
                    FailureKind.network, f"The connection to {call.service} failed or broke."
                ) from None

    async def _checked(self, call: Call, url: httpx.URL) -> str:
        host, port = host_and_port(url)
        if url.scheme != "https" and not self._network.allows_private(host, port):
            raise ProviderError(
                FailureKind.request_refused,
                f"{host}:{port} is only called over https, so that nobody on the way can read the "
                "prompt. Whoever runs this server can allow it with TYR_MODEL_PRIVATE_HOSTS.",
            )
        try:
            return await self._network.address(host, port)
        except AddressNotFound:
            raise ProviderError(
                FailureKind.network, f"The address of {call.service} could not be found."
            ) from None
        except PrivateAddress:
            raise ProviderError(
                FailureKind.request_refused,
                f"{host}:{port} is on a private network. Whoever runs this server can allow it "
                "with TYR_MODEL_PRIVATE_HOSTS.",
            ) from None


async def _data(response: httpx.Response) -> AsyncIterator[str]:
    """The `data` of each server-sent event, up to the closing `[DONE]` that some servers send."""
    if response.headers.get("content-encoding", "identity") != "identity":
        raise httpx.DecodingError("The answer is packed.")
    received = 0
    waiting = bytearray()
    lines: list[str] = []
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > MAX_STREAM_BYTES:
            raise ProviderError(
                FailureKind.provider_unavailable,
                "The answer was too long, so it was cut off.",
                answered=True,
            )
        waiting += chunk
        *whole, rest = waiting.split(b"\n")
        waiting = bytearray(rest)
        for raw in whole:
            line = raw.decode(errors="replace").removesuffix("\r")
            if line.startswith("data:"):
                lines.append(line[5:].removeprefix(" "))
            elif not line and lines:
                data = "\n".join(lines)
                lines = []
                if data == "[DONE]":
                    return
                yield data
    # The last event may arrive without the empty line that should follow it.
    last = waiting.decode(errors="replace").strip()
    if last.startswith("data:"):
        lines.append(last[5:].strip())
    if lines and lines != ["[DONE]"]:
        yield "\n".join(lines)


def _json(call: Call, data: str) -> dict[str, Any]:
    try:
        event = json.loads(data)
    except ValueError:
        event = None
    if not isinstance(event, dict):
        raise unreadable(call)
    return event


def unreadable(call: Call) -> ProviderError:
    return ProviderError(
        FailureKind.provider_unavailable, f"{call.service} sent an answer that cannot be read."
    )


async def _refusal(call: Call, response: httpx.Response) -> ProviderError:
    body = bytearray()
    async for chunk in response.aiter_raw():
        body += chunk
        if len(body) > _MAX_ERROR_BYTES:
            break
    try:
        said = json.loads(body)
    except ValueError:
        said = None
    if isinstance(said, list) and said:
        said = said[0]
    if isinstance(said, dict):
        said = said.get("error") or said
    return failure(call, said, response.status_code)


def failure(call: Call, error: Any, status: int = 0) -> ProviderError:
    """Name a failure from what the provider said. `status` is 0 for one inside a stream."""
    said = error if isinstance(error, str) else ""
    names: list[Any] = []
    if isinstance(error, dict):
        said = str(error.get("message") or error.get("detail") or "")
        names = [error.get("code"), error.get("type"), error.get("status")]
        details = error.get("details")
        if isinstance(details, list):
            names += [d.get("reason") for d in details if isinstance(d, dict)]
        if not status and isinstance(error.get("code"), int):
            status = error["code"]
    kind = next(
        (_KINDS[n.lower()] for n in names if isinstance(n, str) and n.lower() in _KINDS), None
    )
    if kind is None:
        kind = _STATUSES.get(status)
    if kind is None:
        broke = status >= 500 or status < 400
        kind = FailureKind.provider_unavailable if broke else FailureKind.request_refused
    if call.signature:
        said = without_secret(said, call.signature.secret)
    said = said.strip()[:300] or f"status {status}"
    if kind == FailureKind.key_not_usable:
        named = f"the key “{call.credential}”" if call.credential else "a call without a key"
        return ProviderError(kind, f"{call.service} refused {named}: {said}")
    return ProviderError(kind, f"{call.service} said: {said}")
