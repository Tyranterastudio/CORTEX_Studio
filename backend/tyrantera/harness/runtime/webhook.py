"""Tells a chat service, or a server of one's own, that a run waits for a reviewer.

A message says where to look, never what was found: that text is stored and sent nowhere. The
address is a secret for the chat services, so nothing here puts it into an error.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import ssl
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import httpx

from tyrantera.harness.domain.config import GuardrailStage
from tyrantera.harness.runtime.network import (
    AddressNotFound,
    Network,
    PrivateAddress,
    host_and_port,
    parse_url,
)

CONNECT_SECONDS = 5
SEND_SECONDS = 10
MAX_WAIT_SECONDS = 30
_SECRET_PREFIX = "whsec_"  # noqa: S105  As the Standard Webhooks specification writes it.

TITLE = "A run is waiting for a reviewer"
TEST = "This is a test from Tyrantera. Runs that wait for a reviewer will show up here."
_FOUND_IN = {
    GuardrailStage.input: "the request",
    GuardrailStage.context: "the added context",
    GuardrailStage.tool: "a tool call",
    GuardrailStage.output: "the response",
}


class WebhookKind(StrEnum):
    slack = "slack"
    discord = "discord"
    teams = "teams"
    own = "own"


@dataclass(frozen=True)
class Target:
    kind: WebhookKind
    url: str = field(repr=False)
    # Signs what goes to one's own server. The chat services have no use for it.
    secret: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Notice:
    review_id: uuid.UUID
    harness: str
    policy: str
    stage: GuardrailStage
    by_application: bool
    expires_at: datetime

    @property
    def seconds_left(self) -> int:
        return max(0, round((self.expires_at - datetime.now(UTC)).total_seconds()))


class WebhookError(Exception):
    """A failed call. The message is shown in Settings, so it holds no address and no content."""

    def __init__(self, message: str, *, retryable: bool = False, wait: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.wait = wait


def new_signing_secret() -> str:
    return _SECRET_PREFIX + base64.b64encode(secrets.token_bytes(32)).decode()


def signature(secret: str, message_id: str, timestamp: int, body: bytes) -> str:
    """As in the Standard Webhooks specification, which has libraries for most languages."""
    key = base64.b64decode(secret.removeprefix(_SECRET_PREFIX))
    signed = f"{message_id}.{timestamp}.".encode() + body
    return "v1," + base64.b64encode(hmac.digest(key, signed, hashlib.sha256)).decode()


def message(kind: WebhookKind, notice: Notice | None, link: str) -> dict[str, Any]:
    """The body for this service. Without a notice it is a test."""
    if kind == WebhookKind.own:
        return _event(notice, link)
    title, facts = (TITLE, _facts(notice)) if notice else (TEST, {})
    if kind == WebhookKind.slack:
        lines = [f"*{title}*", *(f"{k}: {_slack(v)}" for k, v in facts.items())]
        lines.append(f"<{link}|Open reviews>")
        # `verbatim` keeps Slack from making links and mentions out of plain text.
        text = {"type": "mrkdwn", "verbatim": True, "text": "\n".join(lines)}
        return {"text": title, "blocks": [{"type": "section", "text": text}]}
    if kind == WebhookKind.discord:
        lines = [f"**{title}**", *(f"{k}: {_discord(v)}" for k, v in facts.items())]
        return {
            "content": "\n".join([*lines, f"<{link}>"]),
            "allowed_mentions": {"parse": []},
        }
    # Runs of a rich text block are not read as Markdown, unlike an ordinary text block.
    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.2",
        "body": [
            {"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True},
            *(
                {
                    "type": "RichTextBlock",
                    "inlines": [{"type": "TextRun", "text": f"{k}: {_one_line(v)}"}],
                }
                for k, v in facts.items()
            ),
        ],
        "actions": [{"type": "Action.OpenUrl", "title": "Open reviews", "url": link}],
    }
    attachment = {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
    return {"type": "message", "attachments": [attachment]}


def _facts(notice: Notice) -> dict[str, str]:
    minutes = round(notice.seconds_left / 60)
    left = f"{minutes} minutes" if minutes > 1 else "About a minute"
    return {
        "Harness": notice.harness,
        "Policy": f"{notice.policy}, on {_FOUND_IN[notice.stage]}",
        "Started by": "An application" if notice.by_application else "A person",
        "Time left": left,
    }


def _event(notice: Notice | None, link: str) -> dict[str, Any]:
    data: dict[str, Any] = {"reviews_url": link}
    if notice:
        data |= {
            "review_id": str(notice.review_id),
            "harness": notice.harness,
            "policy": notice.policy,
            "stage": notice.stage,
            "started_by": "application" if notice.by_application else "person",
            "seconds_left": notice.seconds_left,
            "expires_at": notice.expires_at.isoformat(),
        }
    return {
        "type": "review.waiting" if notice else "webhook.test",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": data,
    }


def _one_line(text: str) -> str:
    """Without line breaks, or characters that are not seen but change how others are shown."""
    seen = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in text)
    return " ".join(seen.split())


def _slack(text: str) -> str:
    return _one_line(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _discord(text: str) -> str:
    """Every ASCII sign, which covers its Markdown, mentions, and the start of a link."""
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", _one_line(text))


class WebhookSender:
    def __init__(self, network: Network) -> None:
        self._network = network
        self._tls = ssl.create_default_context()

    def allows_private(self, host: str, port: int) -> bool:
        return self._network.allows_private(host, port)

    async def send(
        self,
        target: Target,
        message_id: str,
        body: dict[str, Any],
        still_wanted: Callable[[], bool] = lambda: True,
    ) -> bool:
        """Try once. False when it was no longer wanted, and `WebhookError` when it failed."""
        url = parse_url(target.url)
        host, port = host_and_port(url)
        if url.scheme != "https" and not self.allows_private(host, port):
            raise WebhookError("The address is not https any more. Store it again.")
        address = await self._address(host, port)
        content = json.dumps(body, ensure_ascii=False).encode()
        headers = {
            "Host": url.netloc.decode(),
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "Tyrantera",
        }
        if target.secret:
            now = int(time.time())
            headers |= {
                "webhook-id": message_id,
                "webhook-timestamp": str(now),
                "webhook-signature": signature(target.secret, message_id, now, content),
            }
        if not still_wanted():
            return False
        # What went out without an answer may have arrived. Only one's own server can tell by the
        # id that it has seen a message before, so a chat is not told twice.
        again = target.kind == WebhookKind.own
        try:
            async with (
                asyncio.timeout(SEND_SECONDS),
                httpx.AsyncClient(
                    verify=self._tls,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(SEND_SECONDS, connect=CONNECT_SECONDS),
                ) as client,
                # The answer's text is never read, so its size does not matter.
                client.stream(
                    "POST",
                    url.copy_with(host=address),
                    headers=headers,
                    content=content,
                    extensions={"sni_hostname": host},
                ) as response,
            ):
                _check(response)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise WebhookError("The server could not be reached.", retryable=True) from None
        except (TimeoutError, httpx.TimeoutException):
            raise WebhookError("The server took too long to answer.", retryable=again) from None
        except httpx.HTTPError:
            raise WebhookError("The connection broke.", retryable=again) from None
        return True

    async def _address(self, host: str, port: int) -> str:
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                return await self._network.address(host, port)
        except (AddressNotFound, TimeoutError):
            raise WebhookError("The server could not be found.", retryable=True) from None
        except PrivateAddress:
            raise WebhookError(
                f"{host}:{port} is on a private network. Whoever runs this server can allow it "
                "with TYR_TOOL_PRIVATE_HOSTS."
            ) from None


def _check(response: httpx.Response) -> None:
    status = response.status_code
    if response.is_success:
        return
    if response.is_redirect:
        raise WebhookError("The server answered with a redirect, which is not followed.")
    said = f"The server answered with status {status}."
    if status == 400:
        said += " Check that the service is the right one for this address."
    elif status in (401, 403, 404, 410):
        said += " The address may have been removed there. Make a new one and store it."
    wait = response.headers.get("retry-after", "")
    raise WebhookError(
        said,
        retryable=status == 429 or status >= 500,
        wait=min(int(wait), MAX_WAIT_SECONDS) if re.fullmatch(r"[0-9]{1,6}", wait) else 0,
    )
