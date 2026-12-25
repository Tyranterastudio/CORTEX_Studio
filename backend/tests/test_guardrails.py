"""Policies are enforced on real runs. The model is the scripted stand-in from `test_runs`."""

import json
import time

import pytest

from tests.conftest import SignUp
from tests.test_runs import SCHEMA, FakeOllama, config, ollama, run, says
from tyrantera.harness.domain.config import Guardrail, HarnessConfig
from tyrantera.harness.runtime.detect import citations, detectors, find, redact
from tyrantera.harness.runtime.prepare import run_blockers

__all__ = ["ollama"]

# Put together here, so that scanners do not take this file for a leak.
GITHUB_TOKEN = "ghp_" + "a1B2" * 9
CARD = "4111 1111 1111 1111"


def policy(kind: str, stage: str = "output", then: str = "block", **settings) -> dict:
    return {"id": "p", "kind": kind, "stage": stage, "enforcement": then, "settings": settings}


def guarded(*policies: dict, **modules) -> dict:
    named = [{**p, "id": f"p{i}"} for i, p in enumerate(policies)]
    return config(guardrails={"policies": named}, **modules)


def labels(kind: str, text: str, **settings) -> list[str]:
    wanted = detectors(Guardrail.model_validate(policy(kind, **settings)))
    return [f.label for f in find(text, wanted)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to ada.l+x@mail.example.co.uk today", ["email address"]),
        (f"Card {CARD}, exp 12/28", ["card number"]),
        ("Ref 12 4111111111111111 ok", ["card number"]),
        ("4111 1111 1111 1112", []),
        ("Call +44 20 7946 0958 or (555) 123-4567.", ["phone number", "phone number"]),
        ("From 192.168.0.1 and 2001:db8::1.", ["IP address", "IP address"]),
        ("On 2026-12-25 10:30, 300 of 1,024 std::vector v1.2.3", []),
    ],
)
def test_personal_information(text: str, expected: list[str]):
    assert labels("personal_information", text) == expected


def test_only_the_chosen_personal_information_is_found():
    text = f"a@example.com {CARD}"
    assert labels("personal_information", text, personal_data=["email"]) == ["email address"]


@pytest.mark.parametrize(
    "text",
    [
        GITHUB_TOKEN,
        "AKIA" + "ABCDEFGH12345678",
        "sk-" + "proj-abcdefghij0123456789",
        "password" + ": hunter2hunter2",
        "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_secrets(text: str):
    wanted = detectors(Guardrail.model_validate(policy("secret_leakage")))
    found = find(f"x {text} y", wanted)
    assert redact(f"x {text} y", found) == "x [secret removed] y"


def test_prohibited_phrases_are_whole_words_in_any_case():
    text = "Project   FALCON, falconry, (falcon) c++"
    terms = ["falcon", "project falcon", "c++"]
    assert len(labels("prohibited_content", text, terms=terms)) == 3


def test_citations_count_sources_once():
    assert citations("A [1], b [2], a [1]. [1] https://a.example [2] https://b.example") == 2
    assert citations("None") == 0


@pytest.mark.parametrize(
    "text",
    [
        "1 " * 250_000,
        "1" * 500_000,
        "a@" * 250_000,
        "a." * 250_000,
        "-----BEGIN PRIVATE KEY-----" * 18_000,
        "eyJ" * 160_000,
        "password=" * 55_000,
        "f:" * 250_000,
    ],
)
def test_hostile_text_does_not_stall_detection(text: str):
    started = time.monotonic()
    labels("personal_information", text)
    labels("secret_leakage", text)
    assert time.monotonic() - started < 10


async def test_a_blocked_request_never_reaches_the_model(sign_up: SignUp, ollama: FakeOllama):
    cfg = guarded(policy("secret_leakage", "input"))
    _, result = await run(await sign_up("Ada"), cfg, values={"user_message": GITHUB_TOKEN})
    assert not ollama.asked
    assert (result["run"]["status"], result["run"]["error_code"]) == ("failed", "policy_blocked")
    decision = result["run"]["steps"][0]
    assert (decision["type"], decision["decision"]) == ("policy", "blocked")
    assert decision["detail"] == "Found 1 secret in the request."
    assert GITHUB_TOKEN not in json.dumps(result)


async def test_redaction_covers_the_whole_request(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says("Fine")]
    cfg = guarded(
        policy("personal_information", "input", "redact"),
        policy("personal_information", "context", "redact"),
        instructions={
            "system": "About {{who}}: {{retrieved_context}}",
            "variables": [{"name": "who", "type": "object"}],
        },
    )
    _, result = await run(
        await sign_up("Ada"),
        cfg,
        values={
            "user_message": "I am a@example.com",
            "who": {"mail": ["b@example.com"]},
            "retrieved_context": "c@example.com",
        },
        history=[{"role": "user", "text": "d@example.com"}],
    )
    assert result["output"] == "Fine"
    sent = json.dumps(ollama.asked)
    assert "@example.com" not in sent and sent.count("[email address removed]") == 4
    assert "Found 3 email addresses" in result["run"]["steps"][0]["detail"]


async def test_a_blocked_response_is_never_shown(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says(f"The key is {GITHUB_TOKEN}")]
    events, result = await run(await sign_up("Ada"), guarded(policy("secret_leakage")))
    assert result["output"] is None
    assert result["run"]["error_code"] == "policy_blocked"
    assert not [e for e in events if e["type"] == "delta"]
    assert GITHUB_TOKEN not in json.dumps(events)


async def test_a_response_is_redacted_before_it_is_shown(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says("Mail a@example.com")]
    cfg = guarded(policy("personal_information", then="redact"))
    events, result = await run(await sign_up("Ada"), cfg)
    assert result["output"] == "Mail [email address removed]"
    assert "a@example.com" not in json.dumps(events)


async def test_escaped_json_does_not_hide_anything(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says('{"answer": "a\\u0040example.com"}')]
    cfg = guarded(
        policy("personal_information", then="redact"),
        output={"format": "json", "json_schema": SCHEMA},
    )
    _, result = await run(await sign_up("Ada"), cfg)
    assert json.loads(result["output"]) == {"answer": "[email address removed]"}


async def test_redaction_that_breaks_the_schema_is_refused(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says('{"answer": "a@example.com"}')]
    schema = {**SCHEMA, "properties": {"answer": {"type": "string", "maxLength": 15}}}
    cfg = guarded(
        policy("personal_information", then="redact"),
        output={"format": "json", "json_schema": schema},
    )
    _, result = await run(await sign_up("Ada"), cfg)
    assert (result["output"], result["run"]["error_code"]) == (None, "policy_blocked")


async def test_warnings_let_the_response_through(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [says("Because I say so")]
    cfg = guarded(
        policy("required_citations", then="warn"),
        policy("prohibited_content", then="log", terms=["because"]),
        policy("secret_leakage", then="log"),
    )
    events, result = await run(await sign_up("Ada"), cfg)
    assert result["output"] == "Because I say so"
    decided = [s["decision"] for s in result["run"]["steps"] if s["type"] == "policy"]
    assert decided == ["warned", "logged", "passed"]
    assert any(e["type"] == "delta" for e in events)


@pytest.mark.parametrize(
    ("item", "path"),
    [
        (policy("domain_restriction", "input", topics=["a"]), None),
        (policy("secret_leakage", then="require_approval"), None),
        (policy("secret_leakage", then="escalate"), "guardrails.policies[0].enforcement"),
        ({**policy("prompt_injection"), "enabled": False}, None),
        (policy("secret_leakage", "tool"), None),
    ],
)
def test_policies_that_cannot_be_enforced_stop_the_run(item: dict, path: str | None):
    blockers = run_blockers(HarnessConfig.model_validate(guarded(item)))
    assert [b.path for b in blockers] == ([path] if path else [])
