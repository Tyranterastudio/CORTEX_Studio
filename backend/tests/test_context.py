import pytest

from tests.conftest import SignUp
from tyrantera.harness.domain.config import ContextSourceKind, HarnessConfig
from tyrantera.harness.domain.context import AssembledContext, assemble

HISTORY = ContextSourceKind.conversation_history
DOCUMENTS = ContextSourceKind.retrieved_documents
USER = ContextSourceKind.user_input


def run(sources: list[dict], contents: dict, room: int = 10_000) -> AssembledContext:
    """Assemble with exactly `room` tokens left for sources. A token is 2.5 characters here."""

    def config(limit: int) -> HarnessConfig:
        return HarnessConfig.model_validate(
            {"context": {"sources": sources}, "limits": {"max_input_tokens": limit}}
        )

    fixed = 1_000 - assemble(config(1_000), {}).available_tokens
    return assemble(config(fixed + room), contents)


TEN = "x" * 25  # ten tokens


@pytest.mark.parametrize(
    ("mode", "kept", "status"),
    [
        ("drop_oldest", [None, "b" * 25, "c" * 25], "trimmed"),
        ("drop_newest", ["a" * 25, "b" * 25, None], "trimmed"),
        ("truncate_end", ["a" * 25, "b" * 25, "c" * 12], "trimmed"),
        ("reject", ["a" * 25, "b" * 25, "c" * 25], "refused"),
    ],
)
def test_a_cap_cuts_the_way_the_source_asks(mode: str, kept: list, status: str):
    source = {"kind": HISTORY, "max_tokens": 25, "truncation": mode}
    result = run([source], {HISTORY: ["a" * 25, "b" * 25, "c" * 25]})
    assert result.sources[0].kept == kept
    assert result.sources[0].status == status
    assert result.refused is (mode == "reject")


def test_what_remains_never_has_a_gap():
    source = {"kind": HISTORY, "max_tokens": 15}
    result = run([source], {HISTORY: ["a", "b" * 50, "c" * 25]})
    assert result.sources[0].kept == [None, None, "c" * 25]


def test_low_priority_sources_are_cut_first():
    sources = [
        {"kind": USER, "priority": 100, "truncation": "reject"},
        {"kind": HISTORY, "priority": 50},
        {"kind": DOCUMENTS, "priority": 10},
    ]
    contents = {USER: [TEN], HISTORY: [TEN, TEN], DOCUMENTS: [TEN, TEN]}
    statuses = [s.status.value for s in run(sources, contents, room=30).sources]
    assert statuses == ["included", "included", "dropped"]
    result = run(sources, contents, room=20)
    assert [s.status.value for s in result.sources] == ["included", "trimmed", "dropped"]
    assert result.kept_tokens == 20
    assert run(sources, contents, room=5).refused


def test_equal_priorities_cut_the_last_listed_first():
    result = run([{"kind": HISTORY}, {"kind": DOCUMENTS}], {HISTORY: [TEN], DOCUMENTS: [TEN]}, 10)
    assert [s.status.value for s in result.sources] == ["included", "dropped"]


def test_sources_that_are_off_are_left_out():
    result = run([{"kind": HISTORY, "enabled": False}, {"kind": USER}], {HISTORY: [TEN]})
    assert [(s.kind, s.status.value) for s in result.sources] == [(USER, "empty")]


async def test_context_endpoint(sign_up: SignUp):
    ada = await sign_up("Ada")
    url = "/v1/harness-config/context"
    body = {"config": {}, "contents": {"user_input": ["Hello"]}}
    response = await ada.http.post(url, json=body)
    assert response.status_code == 200
    assert response.json()["sources"][0]["kept"] == ["Hello"]

    odd = '{"config": {}, "contents": {"user_input": ["\\ud800"]}}'
    headers = {"Content-Type": "application/json"}
    assert (await ada.http.post(url, content=odd, headers=headers)).status_code == 422
    ada.http.cookies.clear()
    assert (await ada.http.post(url, json=body)).status_code == 401
