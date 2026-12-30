import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator
from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.core.vault import Vault
from tyrantera.harness.credentials import model_urls, seal
from tyrantera.harness.domain.config import Provider, Slug
from tyrantera.harness.models import Credential, Harness, HarnessRevision
from tyrantera.harness.runtime.http_tool import OWN_HEADERS
from tyrantera.harness.runtime.network import Network, origin_of, parse_url
from tyrantera.identity.access import Access, Permission, require, visible_harnesses

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/credentials", tags=["credentials"])

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanManage = Annotated[Access, Depends(require(Permission.credentials_manage))]


class SecretIn(BaseModel):
    secret: SecretStr = Field(description="The API key. It is encrypted and never returned.")

    @field_validator("secret")
    @classmethod
    def _can_be_sent(cls, value: SecretStr) -> SecretStr:
        text = value.get_secret_value().strip()
        # Short ones could not be told apart from ordinary text when removing them from answers.
        if not re.fullmatch(r"[!-~]{8,4000}", text):
            raise ValueError("Enter 8 to 4,000 characters, without spaces or accents.")
        return SecretStr(text)


class CredentialIn(SecretIn):
    name: Slug
    origin: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = Field(
        description="The only server the key is sent to, such as `https://api.example.com`."
    )
    header: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{1,100}$")] = "Authorization"
    scheme: Literal["Bearer", "Basic", "Token", ""] = Field(
        default="Bearer", description="Written before the key in the header."
    )

    @field_validator("header")
    @classmethod
    def _header_is_free(cls, value: str) -> str:
        if value.lower() in OWN_HEADERS:
            raise ValueError("Tyrantera sets this header itself.")
        return value


class CredentialOut(BaseModel):
    name: str
    origin: str
    header: str
    scheme: str
    readable: bool = Field(description="False when the server lost the key it was encrypted with.")
    used_by: list[str] = Field(description="Harnesses whose latest revision names it.")
    updated_at: datetime


class CredentialList(BaseModel):
    can_store: bool = Field(description="Whether this server has a key to encrypt with.")
    model_origins: dict[Provider, str] = Field(
        description="The server that each provider's keys are for. Without those that are turned "
        "off, and those whose address is part of a harness."
    )
    items: list[CredentialOut]


def _vault(request: Request) -> Vault:
    vault: Vault | None = request.app.state.vault
    if vault is None:
        raise Conflict(
            "This server has no key to encrypt with. Set TYR_SECRET_KEY and restart it.",
            code="no_secret_key",
        )
    return vault


def _origin(text: str, networks: Sequence[Network]) -> str:
    try:
        url = parse_url(text)
    except httpx.InvalidURL:
        url = httpx.URL("")
    plain = not (url.userinfo or url.query or url.fragment) and url.path in ("", "/")
    if url.scheme not in ("http", "https") or not url.host or not plain:
        raise Invalid("Write only the start of the address, such as https://api.example.com.")
    if url.scheme == "http" and not any(
        n.allows_private(url.host, url.port or 80) for n in networks
    ):
        raise Invalid("A key is only sent over https, so that nobody on the way can read it.")
    return origin_of(url)


def _audit(session: AsyncSession, access: Access, row: Credential, action: str) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="credential",
        target_id=row.id,
        target_label=row.name,
        origin=row.origin,
    )


async def _find(session: AsyncSession, access: Access, name: str) -> Credential:
    row = await session.scalar(
        select(Credential)
        .where(Credential.workspace_id == access.workspace.id, Credential.name == name)
        .with_for_update()
    )
    if row is None:
        raise NotFound("There is no such API key.")
    return row


async def _users(session: AsyncSession, access: Access) -> dict[str, list[str]]:
    """Names of harnesses that this person may see, by the credential they use."""
    named = [
        func.jsonb_path_query_array(HarnessRevision.config, cast(path, JSONPATH))
        for path in ("$.tools.items[*].handler.credential", "$.models.bindings[*].credential")
    ]
    rows = await session.execute(
        select(Harness.name, *named)
        .join(
            HarnessRevision,
            (HarnessRevision.harness_id == Harness.id)
            & (HarnessRevision.number == Harness.head_revision),
        )
        .where(Harness.id.in_(visible_harnesses(access)), Harness.archived_at.is_(None))
        .order_by(Harness.name)
    )
    users: dict[str, list[str]] = {}
    for harness, by_tools, by_models in rows:
        for credential in {c for c in [*by_tools, *by_models] if c is not None}:
            users.setdefault(credential, []).append(harness)
    return users


def _out(row: Credential, vault: Vault | None, used_by: list[str]) -> CredentialOut:
    return CredentialOut(
        name=row.name,
        origin=row.origin,
        header=row.header,
        scheme=row.scheme,
        readable=vault is not None and vault.has_key(row.key_id),
        used_by=used_by,
        updated_at=row.updated_at,
    )


@router.get("")
async def list_credentials(
    access: CanRead, session: SessionDep, settings: SettingsDep, request: Request
) -> CredentialList:
    """What is stored and what uses it. The keys themselves are never returned."""
    vault: Vault | None = request.app.state.vault
    rows = await session.scalars(
        select(Credential)
        .where(Credential.workspace_id == access.workspace.id)
        .order_by(Credential.name)
    )
    users = await _users(session, access)
    return CredentialList(
        can_store=vault is not None,
        model_origins={p: origin_of(httpx.URL(u)) for p, u in model_urls(settings).items()},
        items=[_out(row, vault, users.get(row.name, [])) for row in rows],
    )


@router.post("", status_code=201)
async def add_credential(
    body: CredentialIn, access: CanManage, session: SessionDep, request: Request
) -> CredentialOut:
    vault = _vault(request)
    row = Credential(
        id=uuid.uuid4(),
        workspace_id=access.workspace.id,
        name=body.name,
        origin=_origin(body.origin, request.app.state.networks),
        header=body.header,
        scheme=body.scheme,
        updated_at=datetime.now(UTC),
    )
    await seal(vault, row, body.secret.get_secret_value())
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as error:
        raise Conflict("This name is taken. Choose another.", code="name_taken") from error
    _audit(session, access, row, "credential.added")
    await session.commit()
    users = await _users(session, access)
    return _out(row, vault, users.get(row.name, []))


@router.put("/{name}/secret", status_code=204)
async def replace_secret(
    name: str, body: SecretIn, access: CanManage, session: SessionDep, request: Request
) -> None:
    """Swap the key and keep everything else. The next call uses the new one."""
    vault = _vault(request)
    row = await _find(session, access, name)
    await seal(vault, row, body.secret.get_secret_value())
    row.updated_at = datetime.now(UTC)
    _audit(session, access, row, "credential.replaced")
    await session.commit()


@router.delete("/{name}", status_code=204)
async def remove_credential(name: str, access: CanManage, session: SessionDep) -> None:
    row = await _find(session, access, name)
    _audit(session, access, row, "credential.removed")
    await session.delete(row)
    await session.commit()
