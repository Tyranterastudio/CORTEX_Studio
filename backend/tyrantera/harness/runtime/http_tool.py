"""Calls a tool's HTTP address, without letting it reach this server's own network.

See `network.py` for how addresses are checked.
"""

import json
import ssl
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from pydantic import JsonValue

from tyrantera.harness.domain.config import HttpHandler
from tyrantera.harness.domain.template import path_parameters
from tyrantera.harness.runtime.network import (
    AddressNotFound,
    Network,
    PrivateAddress,
    host_and_port,
    origin_of,
    parse_url,
)

MAX_RESPONSE_BYTES = 64_000

# Set for every call, so a stored key cannot be sent as one of these.
OWN_HEADERS = frozenset(
    {
        *("host", "accept", "accept-encoding", "user-agent", "idempotency-key", "content-type"),
        *("content-length", "transfer-encoding", "connection", "te", "trailer", "upgrade"),
        *("expect", "proxy-authorization"),
    }
)


@dataclass(frozen=True)
class Signature:
    """The header that carries an API key."""

    header: str
    scheme: str
    secret: str = field(repr=False)


# Given the origin a call is about to go to, returns the key for it or raises `ToolError`.
Sign = Callable[[str], Awaitable[Signature]]


class ToolError(Exception):
    """A failed call. The message goes to the model and the history, so it quotes no content."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


class HttpTools:
    def __init__(self, network: Network) -> None:
        self._network = network
        self._tls = ssl.create_default_context()

    async def call(
        self,
        handler: HttpHandler,
        arguments: Mapping[str, JsonValue],
        *,
        call_id: str,
        sign: Sign | None = None,
    ) -> str:
        url, rest = _fill(handler.url, arguments)
        host, port = host_and_port(url)
        address = await self._address(host, port)
        in_query = handler.method in ("GET", "DELETE")
        if in_query and rest:
            if fixed := sorted(url.params.keys() & rest.keys()):
                raise ToolError(f"“{fixed[0]}” is set by the tool's address and cannot be changed.")
            url = url.copy_merge_params({k: _plain(v) for k, v in rest.items()})
        headers = {
            "Host": url.netloc.decode(),
            "Accept": "application/json, text/*;q=0.9",
            # What arrives is counted before it is unpacked, so nothing packed is accepted.
            "Accept-Encoding": "identity",
            "User-Agent": "Tyrantera",
            "Idempotency-Key": call_id,
        }
        signature = await sign(origin_of(url)) if sign else None
        if signature:
            value = f"{signature.scheme} {signature.secret}".strip()
            headers[signature.header] = value
        async with httpx.AsyncClient(
            verify=self._tls,
            follow_redirects=False,
            trust_env=False,
            # The caller sets the deadline for the whole call.
            timeout=None,  # noqa: S113
        ) as client:
            request = client.build_request(
                handler.method,
                url.copy_with(host=address),
                headers=headers,
                json=None if in_query else rest,
                extensions={"sni_hostname": host},
            )
            try:
                response = await client.send(request, stream=True)
                try:
                    text = await _read(response)
                    return without_secret(text, signature.secret) if signature else text
                finally:
                    await response.aclose()
            except httpx.ConnectError:
                raise ToolError("The tool's server did not answer.", retryable=True) from None
            except httpx.HTTPError:
                raise ToolError("The connection to the tool broke.", retryable=True) from None

    async def _address(self, host: str, port: int) -> str:
        try:
            return await self._network.address(host, port)
        except AddressNotFound:
            raise ToolError("The tool's address could not be found.", retryable=True) from None
        except PrivateAddress:
            raise ToolError(
                f"{host}:{port} is on a private network. Whoever runs this server can allow it "
                "with TYR_TOOL_PRIVATE_HOSTS."
            ) from None


def without_secret(text: str, secret: str) -> str:
    """Some servers repeat a request in their answer, and the answer goes to a model."""
    for form in {secret, json.dumps(secret)[1:-1]}:
        text = text.replace(form, "[API key removed]")
    return text


def _fill(template: str, arguments: Mapping[str, JsonValue]) -> tuple[httpx.URL, dict[str, object]]:
    rest: dict[str, object] = dict(arguments)
    filled = template
    for name in path_parameters(template):
        if name not in arguments:
            raise ToolError(f"“{name}” is needed for the address.")
        text = _plain(arguments[name])
        if text in ("", ".", ".."):
            raise ToolError(f"“{name}” cannot be used in the address.")
        filled = filled.replace("{" + name + "}", quote(text, safe=""))
        rest.pop(name, None)
    # Two inputs side by side can make up the “..” that neither may be.
    if {".", ".."} & (set(filled.split("/")) - set(template.split("/"))):
        raise ToolError("The input cannot be used in the address.")
    try:
        return parse_url(filled), rest
    except httpx.InvalidURL:
        raise ToolError("The tool's address is not a web address.") from None


def _plain(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


async def _read(response: httpx.Response) -> str:
    status = response.status_code
    if response.is_redirect:
        raise ToolError("The tool answered with a redirect, which is not followed.")
    if not response.is_success:
        raise ToolError(
            f"The tool answered with status {status}.", retryable=status == 429 or status >= 500
        )
    if response.headers.get("content-encoding", "identity") != "identity":
        raise ToolError("The tool sent a packed answer, which is not accepted.")
    body = bytearray()
    async for chunk in response.aiter_raw():
        body += chunk
        if len(body) > MAX_RESPONSE_BYTES:
            raise ToolError(f"The tool's answer is over {MAX_RESPONSE_BYTES:,} bytes.")
    try:
        return body.decode()
    except UnicodeDecodeError:
        raise ToolError("The tool's answer is not text.") from None
