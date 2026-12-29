"""Policies are enforced on real runs. The model is the scripted stand-in from `test_runs`."""

import json
import random
import re
import time
from collections.abc import Iterable

import pytest

from tests.conftest import SignUp
from tests.test_runs import SCHEMA, FakeOllama, config, ollama, run, says
from tyrantera.harness.domain.config import Guardrail, HarnessConfig
from tyrantera.harness.runtime import detect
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


MEGABYTE = 1_000_000


@pytest.mark.parametrize(
    "piece",
    [
        "1 ",
        "1",
        "4111 ",
        "a@",
        "a@a.",
        "a.",
        "a",
        "-----BEGIN PRIVATE KEY-----",
        "-----BEGIN PRIVATE KEY-----" + "a" * MEGABYTE,
        "eyJ",
        "eyJ-",
        "eyJaaaaaaaaaa.eyJ-",
        "eyJ-" * 900 + ".eyJ-",
        "password=",
        "f:",
    ],
    ids=lambda piece: piece[:20],
)
def test_hostile_text_does_not_stall_detection(piece: str):
    text = (piece * (MEGABYTE // len(piece) + 1))[:MEGABYTE]
    started = time.monotonic()
    labels("secret_leakage", text)
    # It took 5 to 9 seconds for the tokens, and now well under one.
    assert time.monotonic() - started < 3
    labels("personal_information", text)
    assert time.monotonic() - started < 20


def test_terms_that_begin_alike_do_not_stall_detection():
    # Each term used to be tried at each word: minutes, for 1 MB and 500 terms.
    terms = ["a " * 98 + chr(0x4E00 + n) for n in range(498)] + ["a\u017fs" * 20, "as\u017f" * 20]
    started = time.monotonic()
    assert not labels("prohibited_content", "a " * 50_000, terms=terms)
    assert time.monotonic() - started < 3


def test_the_deepest_terms_can_be_compiled():
    terms = ["a" * n for n in range(1, 201)]
    assert len(labels("prohibited_content", f"{'a' * 200} {'a' * 7} {'a' * 201}", terms=terms)) == 2


# What detection must find: the same as these, which are plain to read but slow on hostile text.
_PLAIN_SECRETS = re.compile(
    r"""
    -----BEGIN\ [A-Z ]{0,30}PRIVATE\ KEY-----(?:[^-]|-(?!----))*(?:-----END[A-Z ]{0,40}-----)?
    | \b(?:AKIA|ASIA)[0-9A-Z]{16}\b
    | \bgh[pousr]_[0-9A-Za-z]{36,}
    | \bgithub_pat_[0-9A-Za-z_]{22,}
    | \bglpat-[\w-]{20,}
    | \bnpm_[0-9A-Za-z]{36}\b
    | \bxox[abeoprs]-[0-9A-Za-z-]{10,}
    | \bAIza[\w-]{35}
    | \b[rs]k_(?:live|test)_[0-9A-Za-z]{16,}
    | \bsk-[\w-]{20,}
    | \beyJ[\w-]{10,4000}\.eyJ[\w-]{10,4000}\.[\w-]{10,4000}
    | (?i:\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|passw(?:or)?d)
        ["']?\ {0,3}[:=]\ {0,3}["']?)[^\s"',;]{8,}
    """,
    re.VERBOSE,
)
_PLAIN_EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")


def _plain_terms(terms: list[str]) -> re.Pattern[str]:
    words = (r"\s+".join(map(re.escape, term.split())) for term in terms)
    choices = "|".join(sorted(filter(None, words), key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{choices})(?!\w)", re.IGNORECASE)


def _spans(found: Iterable[detect.Found | re.Match[str]]) -> list[tuple[int, int]]:
    return [f.span() if isinstance(f, re.Match) else (f.start, f.end) for f in found]


JWT = f"eyJ{'h' * 20}.eyJ{'p' * 90}.{'s' * 43}"


@pytest.mark.parametrize(
    "text",
    [
        JWT,
        f"Bearer {JWT}.",
        f"{JWT}.{JWT}",
        f"a.{JWT}",
        f"api_key={JWT}",
        f"token-{JWT}, then AKIA{'A' * 16}",
        f"eyJ{'h' * 20}.{JWT}",
        f"eyJ{'h' * 9}.eyJ{'p' * 10}.{'s' * 10}",
        f"eyJ-eyJ{'h' * 4000}.eyJ{'p' * 4000}.{'s' * 5000}",
        f"eyJ{'h' * 4001}.eyJ{'p' * 10}.{'s' * 10}",
        f"eyJ{'h' * 10}.eyJ{'p' * 4001}.{'s' * 10}",
        f"{'x' * 5000}-{JWT}",
        f"{JWT}-api_key=sk-{'a' * 300}",
    ],
    ids=lambda text: text[:20],
)
def test_a_token_is_found_as_by_its_plain_pattern(text: str):
    assert _spans(detect._secrets(text)) == _spans(_PLAIN_SECRETS.finditer(text))


def test_detection_finds_what_its_plain_patterns_find():
    """Random text from pieces that fit together. The seed keeps it the same every time."""
    pick = random.Random(4)  # noqa: S311
    secret = ["eyJ", "-eyJ", ".eyJ", ".", "-", " ", "a" * 10, "x", "_", "z" * 4000, "y" * 3990]
    secret += ["sk-", "api_key=", "password: ", "AKIA" + "A" * 16, "ghp_" + "a" * 36, "w" * 250]
    secret += ["ASIA" + "0" * 16, "github_pat_" + "b" * 22, "glpat-" + "c" * 20, "npm_" + "d" * 36]
    secret += [
        "xoxb-" + "1" * 10,
        "AIza" + "e" * 35,
        "rk_live_" + "f" * 16,
        "Client-Secret='",
        "PASSWD:",
    ]
    secret += ["-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----", "-----", "\n", "\u00e9"]
    mail = ["a", "@", "a@", "@b.c", "b.c", ".", "-", "+", " ", "x" * 63, "y" * 64, "z" * 65]
    mail += ["@" + "a" * 63 + ".b", "\u00e9", ".c" * 7, "!", "_"]
    # Among them letters that ignoring case makes the same: long s, dotted and dotless i, sharp s.
    word = [*"aAbsSiIkK-.", "ab", "ss", "c++", " ", " ", " ", " ", " ", " ", "\u017f"]
    word += [
        "\u0131",
        "\u0130",
        "\u00df",
        "\u1e9e",
        "\u212a",
        "\u03c2",
        "\u03c3",
        "\ufb05",
        "\ufb06",
    ]
    for _ in range(3_000):
        text = "".join(pick.choices(secret, k=pick.randint(1, 30)))
        assert _spans(detect._secrets(text)) == _spans(_PLAIN_SECRETS.finditer(text))
        text = "".join(pick.choices(mail, k=pick.randint(1, 30)))
        assert _spans(detect._emails(text)) == _spans(_PLAIN_EMAIL.finditer(text))
        terms = ["".join(pick.choices(word, k=pick.randint(1, 6))) for _ in range(6)] + ["a"]
        text = "".join(pick.choices(word, k=40)) + " ".join(terms).swapcase()
        wanted = detectors(Guardrail.model_validate(policy("prohibited_content", terms=terms)))
        assert _spans(find(text, wanted)) == _spans(_plain_terms(terms).finditer(text))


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
    "item",
    [
        policy("domain_restriction", "input", topics=["a"]),
        policy("secret_leakage", then="require_approval"),
        policy("secret_leakage", then="escalate"),
        policy("secret_leakage", "tool"),
    ],
)
def test_no_kind_of_policy_stops_a_harness_from_running(item: dict):
    assert run_blockers(HarnessConfig.model_validate(guarded(item))) == []


@pytest.mark.parametrize("start", ["access_token=", "sk-proj-", "ghp_", "password: "])
def test_a_long_secret_is_removed_to_its_end(start: str) -> None:
    text = f"Use {start}{'a1B2' * 500} for this."
    assert detect.redact(text, list(detect._secrets(text))) == "Use [secret removed] for this."


def test_long_secrets_take_little_time() -> None:
    begun = time.perf_counter()
    for piece in ("api_key=", "sk-", "password:", "ghp_", "xoxb-"):
        list(detect._secrets(piece * 40_000))
    assert time.perf_counter() - begun < 3
