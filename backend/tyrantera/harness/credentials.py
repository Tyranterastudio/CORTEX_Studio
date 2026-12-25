"""API keys that tools send. A key is tied to one server and decrypted only to call it."""

import json
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from tyrantera.core.errors import Invalid
from tyrantera.core.vault import CannotOpen, Sealed, Vault
from tyrantera.harness.domain.config import HarnessConfig, HttpHandler, Module
from tyrantera.harness.domain.validation import Issue, Severity
from tyrantera.harness.models import Credential
from tyrantera.harness.runtime.http_tool import Sign, Signature, ToolError, origin_of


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
            raise ToolError("The API key for this tool is no longer stored.")
        if row.origin != origin:
            raise ToolError("The API key for this tool belongs to another server.")
        try:
            if vault is None:
                raise CannotOpen
            secret = await _open(vault, row)
        except CannotOpen:
            raise ToolError("The API key for this tool cannot be read. Enter it again.") from None
        return Signature(row.header, row.scheme, secret)

    return sign


def _origin(handler: HttpHandler) -> str | None:
    try:
        return origin_of(httpx.URL(handler.url))
    except httpx.InvalidURL:
        return None


async def require_credentials(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    config: HarnessConfig,
    *,
    only: str | None = None,
) -> None:
    """Refuse to start when a tool, or the one named by `only`, cannot use the key it names."""
    needed = [
        (index, tool.name, tool.handler)
        for index, tool in enumerate(config.tools.items)
        if (only is None or tool.name == only)
        and tool.enabled
        and tool.handler
        and tool.handler.credential
    ]
    if not needed:
        return
    rows = await session.execute(
        select(Credential.name, Credential.origin).where(Credential.workspace_id == workspace_id)
    )
    origins = {name: origin for name, origin in rows}
    problems = []
    for index, tool_name, handler in needed:
        key = handler.credential or ""
        if key not in origins:
            message = f"“{tool_name}” uses the API key “{key}”, which this workspace does not have."
        elif origins[key] != _origin(handler):
            message = f"“{tool_name}” cannot use “{key}”, which is only for {origins[key]}."
        else:
            continue
        problems.append(
            Issue(
                module=Module.tools,
                path=f"tools.items[{index}].handler.credential",
                severity=Severity.error,
                code="credential_not_usable",
                message=message,
            )
        )
    if problems:
        raise Invalid(problems[0].message, code="not_runnable", details=problems)
