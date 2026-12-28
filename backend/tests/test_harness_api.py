import asyncio
import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import Api, SignUp
from tests.test_runs import config

CONFIG = {
    "instructions": {"system": "Help customers."},
    "models": {"bindings": [{"id": "main", "provider": "anthropic", "model": "claude-opus-5-6"}]},
}


async def test_create_edit_save_retrieve(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    assert harness["head_revision"] == 1
    assert harness["report"]["modules"]["models"] == "invalid"

    saved = await ada.save(harness, CONFIG, message="First prompt")
    assert saved.status_code == 200
    fetched = (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}")).json()
    assert fetched == saved.json()
    assert fetched["head_revision"] == 2
    assert fetched["config"]["instructions"]["system"] == "Help customers."
    assert fetched["report"]["issues"] == []


async def test_saving_identical_content_adds_no_revision(sign_up: SignUp):
    ada = await sign_up()
    harness = (await ada.save(await ada.create_harness(), CONFIG)).json()
    again = (await ada.save(harness, CONFIG)).json()
    assert again["head_revision"] == harness["head_revision"]


async def test_concurrent_saves_cannot_overwrite_each_other(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    results = await asyncio.gather(
        *(ada.save(harness, {"instructions": {"system": f"v{i}"}}) for i in range(4))
    )
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409]
    conflict = next(r for r in results if r.status_code == 409).json()["error"]
    assert conflict["code"] == "revision_conflict"
    assert conflict["details"] == {"head_revision": 2, "base_revision": 1}


async def test_structurally_invalid_config_is_refused_with_paths(sign_up: SignUp):
    ada = await sign_up()
    response = await ada.save(await ada.create_harness(), {"limits": {"max_steps": 0}})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["loc"] == [
        "body",
        "config",
        "limits",
        "max_steps",
    ]


@pytest.mark.parametrize("value", ["a\x00b", "\ud800"])
async def test_unstorable_text_is_a_client_error(sign_up: SignUp, value: str):
    ada = await sign_up()
    harness = await ada.create_harness()
    body = json.dumps({"base_revision": 1, "config": {"instructions": {"system": value}}})
    response = await ada.http.put(
        f"{ada.ws}/harnesses/{harness['id']}/config",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("depth", [90, 400, 5_000])
async def test_deeply_nested_schema_does_not_crash(sign_up: SignUp, depth: int):
    ada = await sign_up()
    nested = '{"items":' * depth + "{}" + "}" * depth
    body = '{"output":{"format":"json","json_schema":' + nested + "}}"
    response = await ada.http.post(
        "/v1/harness-config/validate", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code in (200, 400, 422), response.text


async def test_restore_appends_and_compare_explains(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    base = f"{ada.ws}/harnesses/{harness['id']}"
    harness = (await ada.save(harness, CONFIG)).json()
    restored = await ada.http.post(f"{base}/revisions/1/restore", json={"base_revision": 2})
    assert restored.json()["head_revision"] == 3
    assert restored.json()["config"]["models"]["bindings"] == []

    revisions = (await ada.http.get(f"{base}/revisions")).json()["items"]
    assert [r["number"] for r in revisions] == [3, 2, 1]
    assert revisions[0]["restored_from"] == 1

    same = (await ada.http.get(f"{base}/compare?before=1&after=3")).json()
    assert same["changes"] == []
    changes = (await ada.http.get(f"{base}/compare?before=1&after=2")).json()["changes"]
    assert {c["path"] for c in changes} == {"instructions.system", "models.bindings[main]"}


async def test_archive_hides_and_locks(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    base = f"{ada.ws}/harnesses/{harness['id']}"
    assert (await ada.http.post(f"{base}/archive")).status_code == 200
    assert (await ada.http.get(f"{ada.ws}/harnesses")).json()["items"] == []
    archived = (await ada.http.get(f"{ada.ws}/harnesses?archived=true")).json()["items"]
    assert [h["id"] for h in archived] == [harness["id"]]
    assert (await ada.save(harness, CONFIG)).json()["error"]["code"] == "archived"
    await ada.http.post(f"{base}/unarchive")
    assert (await ada.save(harness, CONFIG)).status_code == 200


async def test_list_pages_and_escapes_search(sign_up: SignUp):
    ada = await sign_up()
    for name in ("one", "two", "100% real", "three", "four"):
        await ada.create_harness(name)
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await ada.http.get(f"{ada.ws}/harnesses", params=params)).json()
        seen += [h["name"] for h in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ["four", "three", "100% real", "two", "one"]
    found = (await ada.http.get(f"{ada.ws}/harnesses", params={"search": "%"})).json()["items"]
    assert [h["name"] for h in found] == ["100% real"]
    bad = await ada.http.get(f"{ada.ws}/harnesses", params={"cursor": "garbage"})
    assert bad.status_code == 422


async def test_other_workspaces_are_invisible(sign_up: SignUp):
    ada, eve = await sign_up("ada"), await sign_up("eve")
    harness = await ada.create_harness()
    hid = harness["id"]
    # Through Ada's workspace, and by naming Ada's harness inside Eve's own workspace.
    for ws in (ada.ws, eve.ws):
        base = f"{ws}/harnesses/{hid}"
        calls = [
            eve.http.get(base),
            eve.http.patch(base, json={"name": "mine"}),
            eve.http.put(f"{base}/config", json={"base_revision": 1, "config": CONFIG}),
            eve.http.post(f"{base}/archive"),
            eve.http.post(f"{base}/unarchive"),
            eve.http.get(f"{base}/revisions"),
            eve.http.get(f"{base}/revisions/1"),
            eve.http.post(f"{base}/revisions/1/restore", json={"base_revision": 1}),
            eve.http.get(f"{base}/compare?before=1&after=1"),
        ]
        for response in await asyncio.gather(*calls):
            assert response.status_code == 404, response.request.url
    for path in ("harnesses", "members", "audit-events"):
        assert (await eve.http.get(f"{ada.ws}/{path}")).status_code == 404


@pytest.mark.parametrize(
    ("role", "write", "archive", "audit"),
    [
        ("admin", 200, 200, 200),
        ("developer", 200, 403, 403),
        ("evaluator", 403, 403, 403),
        ("operator", 403, 403, 403),
        ("viewer", 403, 403, 403),
    ],
)
async def test_roles(sign_up: SignUp, role: str, write: int, archive: int, audit: int):
    ada, bob = await sign_up("ada"), await sign_up("bob")
    harness = await ada.create_harness()
    await ada.http.post(f"{ada.ws}/members", json={"email": "bob@example.com", "role": role})
    as_bob = Api(bob.http, bob.me)
    as_bob.ws = ada.ws
    base = f"{ada.ws}/harnesses/{harness['id']}"
    assert (await bob.http.get(base)).status_code == 200
    assert (await as_bob.save(harness, CONFIG)).status_code == write
    assert (await bob.http.post(f"{base}/archive")).status_code == archive
    assert (await bob.http.get(f"{ada.ws}/audit-events")).status_code == audit


async def test_every_v1_route_requires_sign_in(client, app):
    public = {"/v1/auth/register", "/v1/auth/login", "/v1/auth/logout", "/v1/harness-config/schema"}
    zero = "00000000-0000-0000-0000-000000000000"
    checked = 0
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/v1") or path in public:
            continue
        url = path.replace("{number}", "1")
        for name in ("workspace_id", "harness_id", "user_id"):
            url = url.replace("{" + name + "}", zero)
        for method in operations:
            response = await client.request(method.upper(), url)
            assert response.status_code == 401, (method, path, response.status_code)
            checked += 1
    assert checked > 15


async def test_changes_are_audited_without_content(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    await ada.save(harness, {"instructions": {"system": "TOP-SECRET-PROMPT"}})
    response = await ada.http.get(f"{ada.ws}/audit-events")
    events = response.json()["items"]
    assert [e["action"] for e in events] == [
        "harness.config_changed",
        "harness.created",
        "workspace.created",
    ]
    assert events[0]["details"] == {"revision": 2, "modules": ["instructions"]}
    assert "TOP-SECRET-PROMPT" not in response.text


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE harness_revisions SET message = 'x'",
        "DELETE FROM harness_revisions",
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "UPDATE releases SET revision = 1",
        "DELETE FROM releases",
        "UPDATE prompt_fragment_revisions SET text = 'x'",
        "DELETE FROM prompt_fragment_revisions",
    ],
)
async def test_history_is_immutable_in_the_database(sign_up: SignUp, app, statement: str):
    ada = await sign_up()
    harness = await ada.create_harness(config=config())
    fragment = {"name": "refunds", "text": "Refund within 30 days."}
    assert (await ada.http.post(f"{ada.ws}/fragments", json=fragment)).status_code == 201
    staged = {"stage": "staging", "revision": 1, "replaces": None}
    url = f"{ada.ws}/harnesses/{harness['id']}/releases"
    assert (await ada.http.post(url, json=staged)).status_code == 201
    async with app.state.sessionmaker() as session:
        with pytest.raises(IntegrityError, match="append-only"):
            await session.execute(text(statement))
        await session.rollback()
        await session.execute(text("DELETE FROM workspaces"))


async def test_validate_fills_defaults_without_saving(sign_up: SignUp):
    ada = await sign_up()
    body = (await ada.http.post("/v1/harness-config/validate", json=CONFIG)).json()
    assert body["report"]["issues"] == []
    assert body["config"]["limits"]["max_steps"] == 8
    assert (await ada.http.get(f"{ada.ws}/harnesses")).json()["items"] == []


async def test_concurrent_restores_conflict_cleanly(sign_up: SignUp):
    ada = await sign_up()
    harness = await ada.create_harness()
    harness = (await ada.save(harness, CONFIG)).json()
    url = f"{ada.ws}/harnesses/{harness['id']}/revisions/1/restore"
    results = await asyncio.gather(
        *(ada.http.post(url, json={"base_revision": 2}) for _ in range(6))
    )
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409, 409]
