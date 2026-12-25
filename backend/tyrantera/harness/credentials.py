"""API keys for tools and models. A key is tied to one server and decrypted only to call it."""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from tyrantera.core.errors import Invalid
from tyrantera.core.vault import CannotOpen, Sealed, Vault
from tyrantera.harness.domain.config import HarnessConfig, Module, Provider
from tyrantera.harness.domain.validation import Issue, Severity
from tyrantera.harness.models import Credential
from tyrantera.harness.runtime.http_tool import Sign, Signature, ToolError, origin_of
from tyrantera.harness.runtime.prepare import reachable


def _bound_to(row: Credential) -> bytes:
    """What a sealed key only opens with, so a changed row cannot send it somewhere else."""
    parts = [str(row.workspace_id), str(row.id), row.origin, row.header, row.scheme]
    return json.dumps(parts).encode()


async def seal(vault: Vault, row: Credential, secret: str) -> None:
    sealed = await vault.seal(secret, _bound_to(row))
    row.key_id, row.sealed = sealed.key_id, sealed.data


async def reseal(vault: Vault, row: Credential) -> None:
    """Encrypt again with the current key."""
    await seal(vault, row, await _open(vault, row))


async def _open(vault: Vault, row: Credential) -> str:
    return await vault.open(Sealed(row.key_id, row.sealed), _bound_to(row))


def signer(
    sessionmaker: async_sessionmaker[AsyncSession],
    vault: Vault | None,
    workspace_id: uuid.UUID,
    name: str,
) -> Sign:
    async def sign(origin: str) -> Signature:
        async with sessionmaker() as session:
            row = await session.scalar(
                select(Credential)
                .where(Credential.workspace_id == workspace_id, Credential.name == name)
                .options(undefer(Credential.sealed))
            )
        if row is None:
            raise ToolError(f"The API key “{name}” is no longer stored.")
        if row.origin != origin:
            raise ToolError(f"The API key “{name}” belongs to another server.")
        try:
            if vault is None:
                raise CannotOpen
            secret = await _open(vault, row)
        except CannotOpen:
            raise ToolError(f"The API key “{name}” cannot be read. Enter it again.") from None
        return Signature(row.header, row.scheme, secret)

    return sign


def _origin(url: str) -> str | None:
    try:
        return origin_of(httpx.URL(url))
    except httpx.InvalidURL:
        return None


@dataclass(frozen=True)
class _Use:
    module: Module
    path: str
    name: str
    credential: str
    origin: str | None


def _tool_uses(config: HarnessConfig, only: str | None = None) -> Iterator[_Use]:
    for index, tool in enumerate(config.tools.items):
        if only is not None and tool.name != only:
            continue
        if tool.enabled and tool.handler and tool.handler.credential:
            yield _Use(
                Module.tools,
                f"tools.items[{index}].handler.credential",
                tool.name,
                tool.handler.credential,
                _origin(tool.handler.url),
            )


def _model_uses(config: HarnessConfig, anthropic_url: str) -> Iterator[_Use]:
    for index, binding in enumerate(reachable(config)):
        if binding.provider == Provider.anthropic and binding.credential:
            path = f"models.bindings[{index}].credential"
            origin = _origin(anthropic_url)
            yield _Use(Module.models, path, binding.id, binding.credential, origin)


async def require_credentials(
    session: AsyncSession, workspace_id: uuid.UUID, config: HarnessConfig, anthropic_url: str
) -> None:
    """Refuse to start when a model or a tool cannot use the key it names."""
    uses = [*_model_uses(config, anthropic_url), *_tool_uses(config)]
    await _require(session, workspace_id, uses)


async def require_tool_credential(
    session: AsyncSession, workspace_id: uuid.UUID, config: HarnessConfig, tool: str
) -> None:
    await _require(session, workspace_id, list(_tool_uses(config, tool)))


async def _require(session: AsyncSession, workspace_id: uuid.UUID, uses: list[_Use]) -> None:
    if not uses:
        return
    rows = await session.execute(
        select(Credential.name, Credential.origin).where(Credential.workspace_id == workspace_id)
    )
    origins = {name: origin for name, origin in rows}
    problems = []
    for use in uses:
        key = use.credential
        if key not in origins:
            message = f"“{use.name}” uses the API key “{key}”, which this workspace does not have."
        elif origins[key] != use.origin:
            message = f"“{use.name}” cannot use “{key}”, which is only for {origins[key]}."
        else:
            continue
        problems.append(
            Issue(
                module=use.module,
                path=use.path,
                severity=Severity.error,
                code="credential_not_usable",
                message=message,
            )
        )
    if problems:
        raise Invalid(problems[0].message, code="not_runnable", details=problems)
