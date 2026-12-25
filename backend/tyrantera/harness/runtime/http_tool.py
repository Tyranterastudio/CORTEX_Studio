"""Calls a tool's HTTP address, without letting it reach this server's own network.

The address is checked after the name is looked up, and the connection goes to the checked address.
A name that resolves to somewhere else a moment later therefore gains nothing.
"""

import asyncio
import ipaddress
import json
import socket
import ssl
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from pydantic import JsonValue

from tyrantera.harness.domain.config import HttpHandler
from tyrantera.harness.domain.template import path_parameters

MAX_RESPONSE_BYTES = 64_000
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

# Set for every call, so a stored key cannot be sent as one of these.
OWN_HEADERS = frozenset(
    {
        *("host", "accept", "accept-encoding", "user-agent", "idempotency-key", "content-type"),
        *("content-length", "transfer-encoding", "connection", "te", "trailer", "upgrade"),
        *("expect", "proxy-authorization"),
    }
)

Resolve = Callable[[str, int], Awaitable[list[str]]]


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


async def _lookup(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in found]


class HttpTools:
    def __init__(self, private_hosts: Collection[str], resolve: Resolve = _lookup) -> None:
        """`private_hosts` are the `host:port` pairs that may be on a private network."""
        self._private_hosts = {h.lower() for h in private_hosts}
        self._resolve = resolve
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
        host, port = url.host, url.port or (443 if url.scheme == "https" else 80)
        address = await self._address(host, port)
        in_query = handler.method in ("GET", "DELETE")
        if in_query and rest:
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
                    return _without(text, signature.secret) if signature else text
                finally:
                    await response.aclose()
            except httpx.ConnectError:
                raise ToolError("The tool's server did not answer.", retryable=True) from None
            except httpx.HTTPError:
                raise ToolError("The connection to the tool broke.", retryable=True) from None

    def is_private_host(self, host: str, port: int) -> bool:
        """Whether whoever runs this server lets tools call this private address."""
        return f"{host}:{port}".lower() in self._private_hosts

    async def _address(self, host: str, port: int) -> str:
        try:
            addresses = await self._resolve(host, port)
        except OSError:
            raise ToolError("The tool's address could not be found.", retryable=True) from None
        if not addresses:
            raise ToolError("The tool's address could not be found.", retryable=True)
        if not self.is_private_host(host, port) and not all(map(_is_public, addresses)):
            raise ToolError(
                f"{host}:{port} is on a private network. Whoever runs this server can allow it "
                "with TYR_TOOL_PRIVATE_HOSTS."
            )
        return addresses[0]


def origin_of(url: httpx.URL) -> str:
    """Scheme, host and port, always written the same way."""
    default = {"https": ":443", "http": ":80"}.get(url.scheme, "")
    return f"{url.scheme}://{url.netloc.decode().lower().removesuffix(default)}"


def _without(text: str, secret: str) -> str:
    """Some servers repeat a request in their answer, and the answer goes to a model."""
    for form in {secret, json.dumps(secret)[1:-1]}:
        text = text.replace(form, "[API key removed]")
    return text


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # These carry an IPv4 address inside, which could be a private one.
        if ip.ipv4_mapped is not None:
            return _is_public(str(ip.ipv4_mapped))
        if ip in _NAT64 or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not ip.is_multicast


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
    try:
        return httpx.URL(filled), rest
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
