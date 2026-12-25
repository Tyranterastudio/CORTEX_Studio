"""Encrypts secrets before they are stored.

`Vault` is what the rest of the code depends on, so that a cloud key service can take the place of
`LocalVault`, which holds its keys in the server's settings.

Run `python -m tyrantera.core.vault` to make a key.
"""

import base64
import binascii
import hashlib
import os
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
_NONCE_BYTES = 12


class CannotOpen(Exception):
    """The secret was sealed with a key this server does not have, or was tampered with."""


@dataclass(frozen=True)
class Sealed:
    key_id: str
    data: bytes


class Vault(Protocol):
    @property
    def key_id(self) -> str:
        """The key that new secrets are sealed with."""

    def has_key(self, key_id: str) -> bool: ...

    async def seal(self, text: str, bound_to: bytes) -> Sealed:
        """Encrypt. Opening needs the same `bound_to`, so a secret cannot be moved elsewhere."""

    async def open(self, sealed: Sealed, bound_to: bytes) -> str:
        """Decrypt, or raise `CannotOpen`."""


class LocalVault:
    """AES-256-GCM. The first key seals; all of them open, so that keys can be replaced."""

    def __init__(self, keys: Sequence[bytes]) -> None:
        # The id tells which key was used and gives nothing away: a key is 256 random bits.
        self._keys = {hashlib.sha256(k).hexdigest()[:16]: AESGCM(k) for k in keys}
        self._current = next(iter(self._keys))

    @property
    def key_id(self) -> str:
        return self._current

    def has_key(self, key_id: str) -> bool:
        return key_id in self._keys

    async def seal(self, text: str, bound_to: bytes) -> Sealed:
        nonce = os.urandom(_NONCE_BYTES)
        data = self._keys[self._current].encrypt(nonce, text.encode(), bound_to)
        return Sealed(self._current, nonce + data)

    async def open(self, sealed: Sealed, bound_to: bytes) -> str:
        key = self._keys.get(sealed.key_id)
        if key is None:
            raise CannotOpen
        nonce, data = sealed.data[:_NONCE_BYTES], sealed.data[_NONCE_BYTES:]
        try:
            return key.decrypt(nonce, data, bound_to).decode()
        except InvalidTag:
            raise CannotOpen from None


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_BYTES)).decode()


def decode_key(text: str) -> bytes:
    try:
        key = base64.b64decode(text.strip(), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != KEY_BYTES:
        raise ValueError(
            "this is not a key. Make one with `uv run python -m tyrantera.core.vault`."
        )
    return key


if __name__ == "__main__":
    print(f"TYR_SECRET_KEY={new_key()}")
