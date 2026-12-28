"""Keeps addresses that people type into a harness away from this server's own network.

A name is looked up once, the answer is checked, and the connection goes to the checked answer. A
name that resolves to somewhere else a moment later therefore gains nothing.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Collection

import httpx

# The only IPv6 addresses in public use. Others can stand for an IPv4 address or a local network.
_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")

Resolve = Callable[[str, int], Awaitable[list[str]]]


class AddressNotFound(Exception):
    pass


class PrivateAddress(Exception):
    pass


async def _lookup(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in found]


class Network:
    def __init__(self, private_hosts: Collection[str], resolve: Resolve = _lookup) -> None:
        """`private_hosts` are the `host:port` pairs that may be on a private network."""
        self._private_hosts = {h.lower() for h in private_hosts}
        self._resolve = resolve

    def allows_private(self, host: str, port: int) -> bool:
        """Whether whoever runs this server lets this private address be called."""
        return f"{host}:{port}".lower() in self._private_hosts

    async def address(self, host: str, port: int) -> str:
        """The address to connect to. Raises when there is none, or when it is a private one."""
        try:
            addresses = await self._resolve(host, port)
        except (OSError, UnicodeError):  # The second is a name that no server can have.
            raise AddressNotFound from None
        if not addresses:
            raise AddressNotFound
        if not self.allows_private(host, port) and not all(map(is_public, addresses)):
            raise PrivateAddress
        return addresses[0]


def parse_url(text: str) -> httpx.URL:
    """Raises `httpx.InvalidURL` for a bad host name too, which httpx only finds when asked."""
    url = httpx.URL(text)
    try:
        _ = url.host
    except UnicodeError:
        raise httpx.InvalidURL("The host name cannot be read.") from None
    return url


def host_and_port(url: httpx.URL) -> tuple[str, int]:
    return url.host, url.port or (443 if url.scheme == "https" else 80)


def origin_of(url: httpx.URL) -> str:
    """Scheme, host and port, always written the same way."""
    default = {"https": ":443", "http": ":80"}.get(url.scheme, "")
    return f"{url.scheme}://{url.netloc.decode().lower().removesuffix(default)}"


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # These carry an IPv4 address inside, which could be a private one.
        if ip.ipv4_mapped is not None:
            return is_public(str(ip.ipv4_mapped))
        if ip not in _GLOBAL_UNICAST or ip.sixtofour is not None or ip.teredo is not None:
            return False
    return ip.is_global and not ip.is_multicast
