"""Projects: who sees the harnesses in them, and what they may do there."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_isolation import HARNESS, WRITES, in_workspace, names, said, send
from tests.test_reviews import join
from tyrantera.harness.reviews import Review
from tyrantera.harness.runtime.engine import ApprovalEvent
from tyrantera.harness.runtime.runner import _Waiting
from tyrantera.identity.access import ROLE_PERMISSIONS, Permission
from tyrantera.identity.models import PROJECT_ROLES, Role


async def add_project(api: Api, name: str = "Orders", **more: object) -> str:
    response = await api.http.post(f"{api.ws}/projects", json={"name": name, **more})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def give(api: Api, project_id: str, person: Api, role: str) -> None:
    url = f"{api.ws}/projects/{project_id}/members/{person.me['id']}"
    response = await api.http.put(url, json={"role": role})
    assert response.status_code == 204, response.text


async def listed(api: Api, ws: str, **params: object) -> list[str]:
    page = (await api.http.get(f"{ws}/harnesses", params=params)).json()
    return sorted(h["name"] for h in page["items"])


@pytest.fixture
async def ada(sign_up: SignUp) -> Api:
    return await sign_up("Ada")


@pytest.fixture
async def bob(ada: Api, sign_up: SignUp) -> Api:
    """Develops in Ada's workspace."""
    bob = await sign_up("Bob")
    await join(ada, bob, "developer")
    return bob


async def test_a_private_project_does_not_exist_for_others(app: FastAPI, ada: Api, bob: Api):
    project = await add_project(ada, private=True)
    hidden = await ada.create_harness("Hidden", project_id=project)
    await ada.create_harness("Shown")
    assert await listed(bob, ada.ws) == ["Shown"]
    assert (await bob.http.get(f"{ada.ws}/projects")).json() == []

    with_harness = [(m, p) for m, p in in_workspace(app) if "harness_id" in names(p)]
    assert len(with_harness) > 30
    for role in PROJECT_ROLES:
        url = f"{ada.ws}/members/{bob.me['id']}"
        assert (await ada.http.patch(url, json={"role": role})).status_code == 200
        for route in with_harness:
            # The same as for one that never was, whatever the role.
            answers = [
                said(await send(bob.http, *route, {"workspace_id": ada.workspace_id, **ids}))
                for ids in ({"harness_id": hidden["id"]}, {"harness_id": uuid.uuid4()})
            ]
            assert answers == [(404, "Harness not found.")] * 2, (role, route)
        found = await bob.http.get(f"{ada.ws}/projects/{project}/members")
        assert said(found) == (404, "Project not found.")
        assert await listed(bob, ada.ws, project_id=project) == []


@pytest.mark.parametrize("private", [True, False])
async def test_the_role_in_the_project_counts(
    app: FastAPI, ada: Api, sign_up: SignUp, private: bool
):
    """Whether it allows more than the role in the workspace or less."""
    project = await add_project(ada, private=private)
    inside = await ada.create_harness("Inside", project_id=project)
    outside = await ada.create_harness("Outside")
    for workspace_role, role in (("viewer", r) for r in PROJECT_ROLES):
        eve = await sign_up(f"{workspace_role}-{role}")
        await join(ada, eve, workspace_role)
        await give(ada, project, eve, role)
        for route, (permission, _) in WRITES.items():
            if not route[1].startswith(HARNESS):
                continue
            for harness, counts in ((inside, role), (outside, workspace_role)):
                ids = {"workspace_id": ada.workspace_id, "harness_id": harness["id"]}
                refused = (await send(eve.http, *route, ids)).status_code == 403
                allowed = permission in ROLE_PERMISSIONS[Role(counts)]
                assert refused != allowed, (role, route, harness["name"])
        for harness, counts in ((inside, role), (outside, workspace_role)):
            found = (await eve.http.get(f"{ada.ws}/harnesses/{harness['id']}")).json()
            assert found["permissions"] == sorted(ROLE_PERMISSIONS[Role(counts)])

    developer = await sign_up("Dev")
    await join(ada, developer, "developer")
    await give(ada, project, developer, "viewer")
    url = f"{ada.ws}/harnesses/{inside['id']}"
    assert (await developer.http.patch(url, json={"name": "x"})).status_code == 403


async def test_an_open_project_keeps_the_role_of_the_workspace(ada: Api, bob: Api):
    project = await add_project(ada)
    harness = await ada.create_harness("Inside", project_id=project)
    [seen] = (await bob.http.get(f"{ada.ws}/projects")).json()
    assert (seen["role"], seen["harness_count"], seen["private"]) == ("developer", 1, False)
    url = f"{ada.ws}/harnesses/{harness['id']}"
    assert (await bob.http.patch(url, json={"name": "Ours"})).status_code == 200

    # From one moment to the next.
    made = await ada.http.patch(f"{ada.ws}/projects/{project}", json={"private": True})
    assert made.json()["private"] is True
    assert (await bob.http.get(url)).status_code == 404


async def test_owners_and_admins_are_over_all_projects(ada: Api, sign_up: SignUp):
    project = await add_project(ada, private=True)
    harness = await ada.create_harness("Inside", project_id=project)
    amy = await sign_up("Amy")
    await join(ada, amy, "viewer")
    await give(ada, project, amy, "viewer")
    member = f"{ada.ws}/members/{amy.me['id']}"
    await ada.http.patch(member, json={"role": "admin"})
    url = f"{ada.ws}/harnesses/{harness['id']}"
    assert (await amy.http.patch(url, json={"name": "Ours"})).status_code == 200
    [row] = (await amy.http.get(f"{ada.ws}/projects/{project}/members")).json()
    assert (row["role"], row["workspace_role"]) == ("viewer", "admin")

    for person in (ada, amy):
        path = f"{ada.ws}/projects/{project}/members/{person.me['id']}"
        refused = await ada.http.put(path, json={"role": "viewer"})
        assert refused.json()["error"]["code"] == "over_all_projects"
    for role in ("owner", "admin"):
        path = f"{ada.ws}/projects/{project}/members/{amy.me['id']}"
        assert (await ada.http.put(path, json={"role": role})).status_code == 422


async def test_someone_can_create_only_where_their_role_allows_it(ada: Api, sign_up: SignUp):
    vic = await sign_up("Vic")
    await join(ada, vic, "viewer")
    mine, open_, hidden = [
        await add_project(ada, name, private=name == "Hidden")
        for name in ("Mine", "Open", "Hidden")
    ]
    create = {"name": "New"}
    url = f"{ada.ws}/harnesses"
    assert (await vic.http.post(url, json={**create, "project_id": mine})).status_code == 403
    await give(ada, mine, vic, "developer")
    for project, status in ((mine, 201), (open_, 403), (hidden, 404), (None, 403)):
        response = await vic.http.post(url, json={**create, "project_id": project})
        assert response.status_code == status, response.text
    # Moving is not theirs either, also not between projects they are in.
    [harness] = (await vic.http.get(url)).json()["items"]
    moved = await vic.http.put(f"{url}/{harness['id']}/project", json={"project_id": None})
    assert moved.status_code == 403


async def test_moving_changes_who_sees_it_and_is_in_the_audit_log(ada: Api, bob: Api):
    project = await add_project(ada, private=True)
    harness = await ada.create_harness("Moves")
    url = f"{ada.ws}/harnesses/{harness['id']}"
    for target, seen in ((project, 404), (None, 200)):
        moved = await ada.http.put(f"{url}/project", json={"project_id": target})
        assert moved.status_code == 204
        assert (await bob.http.get(url)).status_code == seen
        assert (await ada.http.get(url)).json()["project_id"] == target
    unknown = await ada.http.put(f"{url}/project", json={"project_id": str(uuid.uuid4())})
    assert said(unknown) == (404, "Project not found.")
    events = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    assert [e["details"] for e in events if e["action"] == "harness.moved"] == [
        {"from_project": "Orders", "to_project": None},
        {"from_project": None, "to_project": "Orders"},
    ]


async def test_a_project_with_harnesses_cannot_be_deleted(ada: Api):
    project = await add_project(ada, private=True)
    harness = await ada.create_harness("Old", project_id=project)
    await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/archive")
    url = f"{ada.ws}/projects/{project}"
    refused = await ada.http.delete(url)
    assert refused.json()["error"]["code"] == "project_not_empty"
    # An archived one can be moved, or there would be no way out.
    await ada.http.put(f"{ada.ws}/harnesses/{harness['id']}/project", json={"project_id": None})
    assert (await ada.http.delete(url)).status_code == 204
    assert (await ada.http.get(f"{ada.ws}/projects")).json() == []


async def test_names_are_taken_once_in_a_workspace(ada: Api, sign_up: SignUp):
    await add_project(ada)
    other = await add_project(ada, "Other")
    for response in (
        await ada.http.post(f"{ada.ws}/projects", json={"name": " Orders "}),
        await ada.http.patch(f"{ada.ws}/projects/{other}", json={"name": "Orders"}),
    ):
        assert response.json()["error"]["code"] == "name_taken"
    await add_project(await sign_up("Eve"))


async def test_leaving_the_workspace_leaves_its_projects(ada: Api, bob: Api, sign_up: SignUp):
    project = await add_project(ada, private=True)
    await ada.create_harness("Inside", project_id=project)
    await give(ada, project, bob, "developer")
    assert await listed(bob, ada.ws) == ["Inside"]
    await ada.http.delete(f"{ada.ws}/members/{bob.me['id']}")
    await join(ada, bob, "developer")
    assert await listed(bob, ada.ws) == []

    # Only people of the workspace can get a role in it.
    eve = await sign_up("Eve")
    url = f"{ada.ws}/projects/{project}/members/{eve.me['id']}"
    assert (await ada.http.put(url, json={"role": "viewer"})).status_code == 404
    assert (await ada.http.delete(url)).status_code == 404


async def test_used_by_names_only_what_someone_may_see(ada: Api, bob: Api):
    await ada.http.post(f"{ada.ws}/fragments", json={"name": "policy", "text": "Be kind."})
    secret = {"name": "shop", "origin": "https://a.example", "secret": "12345678"}
    assert (await ada.http.post(f"{ada.ws}/credentials", json=secret)).status_code == 201
    project = await add_project(ada, private=True)
    handler = {"url": "https://a.example/x", "credential": "shop"}
    config = {
        "instructions": {
            "system": "{{> policy}}",
            "fragments": [{"name": "policy", "revision": 1, "text": "Be kind."}],
        },
        "tools": {"items": [{"name": "order", "handler": handler}]},
    }
    await ada.create_harness("Hidden", project_id=project, config=config)
    for person, names_ in ((ada, ["Hidden"]), (bob, [])):
        [fragment] = (await person.http.get(f"{ada.ws}/fragments")).json()
        assert [u["harness_name"] for u in fragment["used_by"]] == names_
        [credential] = (await person.http.get(f"{ada.ws}/credentials")).json()["items"]
        assert credential["used_by"] == names_


async def test_reviews_go_to_those_who_may_review_that_harness(
    app: FastAPI, ada: Api, sign_up: SignUp
):
    """An operator of the workspace does not see them, one of the project does."""
    outsider, reviewer = await sign_up("Oscar"), await sign_up("Rita")
    await join(ada, outsider, "operator")
    await join(ada, reviewer, "viewer")
    project = await add_project(ada, private=True)
    harness = await ada.create_harness("Inside", project_id=project)
    reviews = app.state.runner.reviews

    def review(user_id: str) -> Review:
        about = ApprovalEvent(
            approval_id=uuid.uuid4(), escalated=True, policy="p", stage="output", detail="",
            reason="", text="secret",
        )  # fmt: skip
        return Review(
            about=about, run_id=uuid.uuid4(), workspace_id=uuid.UUID(ada.workspace_id),
            harness_id=uuid.UUID(harness["id"]), revision=1, stage=None,
            user_id=uuid.UUID(user_id), access_key_id=None, asked_at=datetime.now(UTC),
        )  # fmt: skip

    waiting = review(ada.me["id"])
    key = waiting.about.approval_id
    reviews._open[key] = waiting
    try:
        url = f"{ada.ws}/reviews"
        # Nobody else is over the project yet.
        assert await reviews._has_reviewer(waiting) is False
        assert (await reviewer.http.get(url)).status_code == 403
        await give(ada, project, reviewer, "operator")
        assert await reviews._has_reviewer(waiting) is True
        assert (await outsider.http.get(url)).json() == []
        for answer in (
            await outsider.http.get(f"{url}/{key}"),
            await outsider.http.post(f"{url}/{key}", json={"approved": True}),
        ):
            assert answer.status_code == 404
        assert not waiting.answer.done()
        [seen] = (await reviewer.http.get(url)).json()
        assert seen["harness_name"] == "Inside"
        answered = await reviewer.http.post(f"{url}/{key}", json={"approved": True})
        assert answered.status_code == 204
        assert waiting.answer.result() is True
    finally:
        reviews._open.clear()


async def test_an_approval_needs_the_role_at_that_moment(app: FastAPI, ada: Api, sign_up: SignUp):
    vic = await sign_up("Vic")
    await join(ada, vic, "viewer")
    project = await add_project(ada, private=True)
    harness = await ada.create_harness("Inside", project_id=project)
    await give(ada, project, vic, "developer")
    runner = app.state.runner
    run_id, call_id = uuid.uuid4(), uuid.uuid4()
    future = asyncio.get_running_loop().create_future()
    runner._waiting[call_id] = _Waiting(
        uuid.UUID(ada.workspace_id), uuid.UUID(harness["id"]), run_id, uuid.UUID(vic.me["id"]),
        future,
    )  # fmt: skip
    url = f"{ada.ws}/runs/{run_id}/approvals/{call_id}"
    try:
        await give(ada, project, vic, "viewer")
        assert (await vic.http.post(url, json={"approved": True})).status_code == 403
        other = await add_project(ada, "Other")
        await give(ada, other, vic, "developer")
        # Running is theirs somewhere now, but not here.
        assert (await vic.http.post(url, json={"approved": True})).status_code == 404
        assert not future.done()
        await give(ada, project, vic, "evaluator")
        assert (await vic.http.post(url, json={"approved": True})).status_code == 204
        assert future.result() is True
    finally:
        runner._waiting.clear()


def test_only_owners_and_admins_manage_projects():
    may = {r for r in Role if Permission.projects_manage in ROLE_PERMISSIONS[r]}
    assert may == {Role.owner, Role.admin}
