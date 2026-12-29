"""What each service is sent, with names that try to be more than names."""

import json
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from tyrantera.core.config import Settings
from tyrantera.harness.domain.config import GuardrailStage
from tyrantera.harness.runtime.webhook import Notice, WebhookKind, message, signature

NASTY = "@everyone <!channel> <@U1> [free](https://evil.example)\n# *hi* `x` \\ & \u202e@here"
LINK = "https://studio.example/w/1/reviews"


def notice(harness: str) -> Notice:
    expires = datetime.now(UTC) + timedelta(seconds=599)
    return Notice(uuid4(), harness, "p_0", GuardrailStage.tool, False, expires)


def test_slack_makes_nothing_of_a_name():
    body = message(WebhookKind.slack, notice(NASTY), LINK)
    [block] = body["blocks"]
    said = block["text"]["text"]
    assert block["text"]["verbatim"] is True
    # The only control sequence is our own link.
    assert re.findall(r"<[^>]*>", said) == [f"<{LINK}|Open reviews>"]
    assert "&lt;!channel&gt;" in said and "&amp;" in said
    assert len(said.splitlines()) == 6
    assert "Policy: p_0, on a tool call" in said and "Time left: 10 minutes" in said
    assert "everyone" not in body["text"]


def test_discord_makes_nothing_of_a_name():
    body = message(WebhookKind.discord, notice(NASTY), LINK)
    assert body["allowed_mentions"] == {"parse": []}
    line = body["content"].splitlines()[1].removeprefix("Harness: ")
    assert not re.search(r"(?<!\\)(?:\\\\)*[@<>\[\]()#*`:/.]", line.replace("\\\\", ""))
    assert len(message(WebhookKind.discord, notice("[" * 80), LINK)["content"]) < 2_000


def test_teams_gets_names_where_markdown_is_not_read():
    [attachment] = message(WebhookKind.teams, notice(NASTY), LINK)["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    card = attachment["content"]
    assert all("everyone" not in b["text"] for b in card["body"] if b["type"] == "TextBlock")
    assert [b["type"] for b in card["body"]] == ["TextBlock", *["RichTextBlock"] * 4]
    assert "\n" not in card["body"][1]["inlines"][0]["text"]
    assert [a["url"] for a in card["actions"]] == [LINK]


def test_a_name_reads_from_left_to_right():
    for kind in (WebhookKind.slack, WebhookKind.discord, WebhookKind.teams):
        sent = json.dumps(message(kind, notice(NASTY), LINK), ensure_ascii=False)
        assert "\u202e" not in sent


def test_the_signature_is_that_of_the_specification():
    """The example of the Standard Webhooks libraries."""
    key = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
    body = b'{"test": 2432232314}'
    made = signature(key, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, body)
    assert made == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_where_links_lead():
    def url(**given: object) -> str:
        return Settings(_env_file=None, **given).studio_url()

    assert url() == "http://localhost:5173"
    assert url(allowed_origins=["https://studio.example"]) == "https://studio.example"
    assert url(allowed_origins=[]) == "http://localhost:8000"
    assert url(public_url="https://tyr.example/") == "https://tyr.example"
    for wrong in ("tyr.example", "https://tyr.example/x", "https://a|b", "javascript:alert(1)"):
        with pytest.raises(ValidationError):
            url(public_url=wrong)
