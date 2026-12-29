"""Where a workspace stores the address that hears about waiting reviews."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.core.vault import Vault
from tyrantera.harness.models import ReviewWebhook
from tyrantera.harness.review_webhook import ReviewWebhooks, seal
from tyrantera.harness.runtime.network import host_and_port, origin_of, parse_url
from tyrantera.harness.runtime.webhook import (
    Target,
    WebhookKind,
    WebhookSender,
    new_signing_secret,
)
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/review-webhook", tags=["reviews"])

CanManage = Annotated[Access, Depends(require(Permission.workspace_manage))]


class ReviewWebhookIn(BaseModel):
    kind: WebhookKind
    url: SecretStr = Field(
        min_length=1,
        max_length=2_000,
        description="The whole address. It is encrypted and never returned.",
    )


class WebhookResult(BaseModel):
    ok: bool
    detail: str
    at: datetime


class ReviewWebhookOut(BaseModel):
    kind: WebhookKind
    host: str
    readable: bool = Field(description="False when the server lost the key it was encrypted with.")
    created_at: datetime
    last: WebhookResult | None = Field(description="What came of the last message.")


class ReviewWebhookSettings(BaseModel):
    can_store: bool = Field(description="Whether this server has a key to encrypt with.")
    link: str = Field(description="Where the link in each message leads.")
    webhook: ReviewWebhookOut | None


class ReviewWebhookSet(BaseModel):
    webhook: ReviewWebhookOut
    signing_secret: str | None = Field(
        description="Verifies the signature of each message, on a server of your own. Shown once."
    )


def _webhooks(request: Request) -> ReviewWebhooks:
    found: ReviewWebhooks = request.app.state.review_webhooks
    return found


def _address(text: str, sender: WebhookSender) -> httpx.URL:
    """Refusals do not repeat the address, because it is a secret."""
    text = text.strip()
    try:
        url = parse_url(text)
    except httpx.InvalidURL:
        url = httpx.URL("")
    printable = text.isascii() and text.isprintable() and " " not in text
    if url.scheme not in ("http", "https") or not url.host or not printable:
        raise Invalid("Paste the whole address, starting with https://.")
    if url.userinfo or url.fragment:
        raise Invalid("The address cannot have a user name, a password or a # in it.")
    if url.scheme == "http" and not sender.allows_private(*host_and_port(url)):
        raise Invalid("The address has to start with https://, so that nobody can read along.")
    if len(origin_of(url)) > 300:
        raise Invalid("The host name is too long.")
    return url


def _out(row: ReviewWebhook, vault: Vault | None) -> ReviewWebhookOut:
    last = None
    if row.last_at is not None:
        last = WebhookResult(ok=bool(row.last_ok), detail=row.last_detail or "", at=row.last_at)
    return ReviewWebhookOut(
        kind=WebhookKind(row.kind),
        host=row.host,
        readable=vault is not None and vault.has_key(row.key_id),
        created_at=row.created_at,
        last=last,
    )


def _audit(
    session: AsyncSession, access: Access, webhook_id: uuid.UUID, kind: str, host: str, action: str
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="review_webhook",
        target_id=webhook_id,
        target_label=host,
        kind=kind,
    )


@router.get("")
async def get_review_webhook(
    access: CanManage, session: SessionDep, request: Request
) -> ReviewWebhookSettings:
    """What is stored, without the address, and what came of the last message."""
    vault: Vault | None = request.app.state.vault
    row = await session.scalar(
        select(ReviewWebhook).where(ReviewWebhook.workspace_id == access.workspace.id)
    )
    return ReviewWebhookSettings(
        can_store=vault is not None,
        link=_webhooks(request).link(access.workspace.id),
        webhook=_out(row, vault) if row else None,
    )


@router.put("")
async def set_review_webhook(
    body: ReviewWebhookIn, access: CanManage, session: SessionDep, request: Request
) -> ReviewWebhookSet:
    """Store the address, in place of an earlier one."""
    vault: Vault | None = request.app.state.vault
    if vault is None:
        raise Conflict(
            "This server has no key to encrypt with. Set TYR_SECRET_KEY and restart it.",
            code="no_secret_key",
        )
    url = _address(body.url.get_secret_value(), _webhooks(request).sender)
    secret = new_signing_secret() if body.kind == WebhookKind.own else None
    row = ReviewWebhook(
        id=uuid.uuid4(),
        workspace_id=access.workspace.id,
        kind=body.kind,
        host=origin_of(url).partition("://")[2],
        created_at=datetime.now(UTC),
    )
    await seal(vault, row, Target(body.kind, str(url), secret))
    # A new id too, so that nothing about the earlier address is taken for this one.
    values = {
        c: getattr(row, c)
        for c in ("id", "workspace_id", "kind", "host", "key_id", "sealed", "created_at")
    } | {"last_at": None, "last_ok": None, "last_detail": None}
    await session.execute(
        insert(ReviewWebhook)
        .values(values)
        .on_conflict_do_update(index_elements=[ReviewWebhook.workspace_id], set_=values)
    )
    _audit(session, access, row.id, row.kind, row.host, "review_webhook.set")
    await session.commit()
    return ReviewWebhookSet(webhook=_out(row, vault), signing_secret=secret)


@router.delete("", status_code=204)
async def remove_review_webhook(access: CanManage, session: SessionDep) -> None:
    row = await session.scalar(
        select(ReviewWebhook)
        .where(ReviewWebhook.workspace_id == access.workspace.id)
        .with_for_update()
    )
    if row is None:
        raise NotFound("No address is stored.")
    _audit(session, access, row.id, row.kind, row.host, "review_webhook.removed")
    await session.delete(row)
    await session.commit()


@router.post("/test")
async def test_review_webhook(
    access: CanManage, session: SessionDep, request: Request
) -> WebhookResult:
    """Send a test message once, and wait for what comes of it."""
    # The other server can be slow, so the database connection goes back first.
    await session.close()
    sent = await _webhooks(request).test(access.workspace.id)
    if sent is None:
        raise NotFound("No address is stored.")
    return WebhookResult(ok=sent.ok, detail=sent.detail, at=sent.at)
