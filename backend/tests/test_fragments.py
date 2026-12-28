"""Prompt fragments: sharing, pinning, checking and rendering them."""

import asyncio

import pytest
from pydantic import ValidationError

from tests.conftest import Api, SignUp
from tyrantera.harness.domain.config import MAX_FRAGMENT_USES, HarnessConfig
from tyrantera.harness.domain.diff import diff
from tyrantera.harness.domain.prompt import render
from tyrantera.harness.domain.validation import draft_budget, validate

REFUNDS = "Refund {{product}} within 30 days."


def fragment(name: str = "refunds", text: str = REFUNDS, revision: int = 1) -> dict:
    return {"name": name, "revision": revision, "text": text}


def config(system: str = "Be kind.\n{{> refunds}}\nBye.", **instructions: object) -> dict:
    variables = [{"name": "product", "required": False, "default": "shoes"}]
    return {
        "instructions": {
            "system": system,
            "variables": variables,
            "fragments": [fragment()],
            **instructions,
        }
    }


def codes(raw: dict) -> list[tuple[str, str]]:
    issues = validate(HarnessConfig.model_validate(raw))
    return [(i.code, i.path) for i in issues if i.path.startswith("instructions")]


async def add(api: Api, name: str = "refunds", text: str = REFUNDS, **extra: object) -> dict:
    response = await api.http.post(
        f"{api.ws}/fragments", json={"name": name, "text": text, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def change(api: Api, text: str, base: int, name: str = "refunds"):
    return await api.http.post(
        f"{api.ws}/fragments/{name}/revisions", json={"text": text, "base_revision": base}
    )


def test_a_fragment_is_put_in_and_its_variables_are_filled():
    [system, *_] = render(HarnessConfig.model_validate(config()), {"product": "a coat"})
    assert "".join(s.text for s in system.segments) == (
        "Be kind.\nRefund a coat within 30 days.\nBye."
    )
    assert [s.text for s in system.segments if s.fragment == "refunds"] == [
        "Refund ",
        "a coat",
        " within 30 days.",
    ]


def test_a_value_that_looks_like_a_fragment_stays_text():
    raw = config("Hi {{product}}", fragments=[fragment(text="SHARED")])
    [system, *_] = render(HarnessConfig.model_validate(raw), {"product": "{{> refunds}}"})
    assert "".join(s.text for s in system.segments) == "Hi {{> refunds}}"


def test_the_budget_counts_the_text_and_not_its_name():
    short = draft_budget(HarnessConfig.model_validate(config()))
    long = config(fragments=[fragment(text="word " * 2_000)])
    assert draft_budget(HarnessConfig.model_validate(long)).estimated_tokens > (
        short.estimated_tokens + 1_000
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (config(), []),
        (config("{{>refunds}} {{ > refunds }}"), []),
        (config("{{> refund}}"), [("fragment_missing", "instructions.system")]),
        (config("{{> Refunds}}"), [("placeholder_malformed", "instructions.system")]),
        (config("Hi {{product}}"), [("fragment_unused", "instructions.fragments[0]")]),
        (config(variables=[]), [("variable_undeclared", "instructions.fragments[0]")]),
        (
            config(variables=[{"name": "product", "sensitive": True}]),
            [("variable_sensitive", "instructions.fragments[0]")],
        ),
    ],
)
def test_validation(raw: dict, expected: list):
    found = codes(raw)
    for item in expected:
        assert item in found
    if not expected:
        assert found == []


def test_a_name_can_only_be_listed_once():
    raw = config(fragments=[fragment(), fragment(revision=2)])
    assert any("fragments" in path for _, path in codes(raw))


def test_uses_are_limited_so_that_a_small_request_cannot_grow():
    HarnessConfig.model_validate(config("{{> refunds}}" * MAX_FRAGMENT_USES))
    with pytest.raises(ValidationError, match="50 times"):
        HarnessConfig.model_validate(
            config("{{> refunds}}" * MAX_FRAGMENT_USES, developer="{{> refunds}}")
        )


def test_comparing_names_the_fragment():
    before = HarnessConfig.model_validate(config()).canonical()
    after = HarnessConfig.model_validate(
        config(fragments=[fragment(text="New", revision=2)])
    ).canonical()
    assert {c.path for c in diff(before, after)} == {
        "instructions.fragments[refunds].revision",
        "instructions.fragments[refunds].text",
    }


async def test_a_harness_keeps_its_copy_until_it_is_updated(sign_up: SignUp):
    ada = await sign_up()
    created = await add(ada, description="What we refund")
    assert (created["revision"], created["variables"], created["used_by"]) == (1, ["product"], [])
    harness = await ada.create_harness(config=config())

    changed = (await change(ada, "No refunds.", 1)).json()
    assert (changed["revision"], changed["text"]) == (2, "No refunds.")
    assert changed["used_by"] == [
        {"harness_id": harness["id"], "harness_name": "Support", "revision": 1}
    ]
    kept = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}")).json()
    assert kept["config"]["instructions"]["fragments"] == [fragment()]

    updated = config(fragments=[fragment(text="No refunds.", revision=2)])
    assert (await ada.save(harness, updated)).status_code == 200
    [listed] = (await ada.http.get(f"{ada.ws}/fragments")).json()
    assert listed["used_by"][0]["revision"] == 2
    history = (await ada.http.get(f"{ada.ws}/fragments/refunds/revisions?limit=1")).json()
    assert ([r["text"] for r in history["items"]], history["next_before"]) == (["No refunds."], 2)

    # An older revision of the harness still has a copy that can be checked.
    url = f"{ada.ws}/harnesses/{harness['id']}/revisions/1/restore"
    assert (await ada.http.post(url, json={"base_revision": 2})).status_code == 200


@pytest.mark.parametrize(
    "copy", [fragment(text="Forged"), fragment(revision=9), fragment(name="other")]
)
async def test_a_copy_has_to_match_the_original(sign_up: SignUp, copy: dict):
    ada = await sign_up()
    await add(ada)
    harness = await ada.create_harness()
    response = await ada.save(harness, config(fragments=[copy]))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "fragment_mismatch"
    created = await ada.http.post(
        f"{ada.ws}/harnesses", json={"name": "X", "config": config(fragments=[copy])}
    )
    assert created.status_code == 422


async def test_other_workspaces_see_nothing(sign_up: SignUp):
    ada, eve = await sign_up(), await sign_up("eve")
    await add(ada)
    assert (await eve.http.get(f"{eve.ws}/fragments")).json() == []
    assert (await eve.http.get(f"{ada.ws}/fragments")).status_code == 404
    assert (await eve.http.get(f"{eve.ws}/fragments/refunds/revisions")).status_code == 404
    assert (await change(eve, "Mine", 1)).status_code == 404
    refused = await eve.http.post(f"{eve.ws}/harnesses", json={"name": "X", "config": config()})
    assert refused.json()["error"]["message"].endswith("is not in this workspace.")
    await add(eve, text="Eve has her own.")


async def test_only_people_who_edit_harnesses_can_change_one(sign_up: SignUp):
    ada, vic = await sign_up(), await sign_up("vic")
    await add(ada)
    for role in ("viewer", "evaluator", "operator"):
        await ada.http.post(f"{ada.ws}/members", json={"email": "vic@example.com", "role": role})
        user = f"{ada.ws}/members/{vic.me['id']}"
        assert (await ada.http.patch(user, json={"role": role})).status_code == 200
        url = f"{ada.ws}/fragments"
        assert (await vic.http.get(url)).status_code == 200
        body = {"name": "x", "text": "x"}
        assert (await vic.http.post(url, json=body)).status_code == 403
        assert (await vic.http.patch(f"{url}/refunds", json={"archived": True})).status_code == 403
        save = {"text": "x", "base_revision": 1}
        assert (await vic.http.post(f"{url}/refunds/revisions", json=save)).status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"name": "refunds"},
        {"name": "Not a slug"},
        {"name": "x", "text": " \n "},
        {"name": "x", "text": "x" * 20_001},
        {"name": "x", "text": "{{> refunds}}"},
        {"name": "x", "text": "{{Not a name}}"},
        {"name": "x", "text": "a\x00b"},
    ],
)
async def test_what_cannot_be_created(sign_up: SignUp, body: dict):
    ada = await sign_up()
    await add(ada)
    response = await ada.http.post(f"{ada.ws}/fragments", json={"text": "Fine", **body})
    assert response.status_code == (409 if body == {"name": "refunds"} else 422)


async def test_saves_at_the_same_time_cannot_overwrite_each_other(sign_up: SignUp):
    ada = await sign_up()
    await add(ada)
    results = await asyncio.gather(*(change(ada, f"Text {n}", 1) for n in range(4)))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409]
    [latest] = (await ada.http.get(f"{ada.ws}/fragments")).json()
    again = await change(ada, latest["text"], 2)
    assert again.json()["revision"] == 2


async def test_archiving_leaves_harnesses_working(sign_up: SignUp):
    ada = await sign_up()
    await add(ada)
    harness = await ada.create_harness(config=config())
    url = f"{ada.ws}/fragments/refunds"
    archived = (await ada.http.patch(url, json={"archived": True})).json()
    assert archived["archived_at"] is not None
    assert (await change(ada, "x", 1)).json()["error"]["code"] == "archived"
    assert (await ada.save(harness, config("New. {{> refunds}}"))).status_code == 200
    restored = await ada.http.patch(url, json={"archived": False, "description": "Back"})
    assert (restored.json()["archived_at"], restored.json()["description"]) == (None, "Back")

    events = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    actions = [e["action"] for e in events if e["action"].startswith("fragment.")]
    assert actions == [
        "fragment.described",
        "fragment.unarchived",
        "fragment.archived",
        "fragment.created",
    ]
