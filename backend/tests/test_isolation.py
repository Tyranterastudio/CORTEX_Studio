"""Every route, taken from the API's own description, against people who may not use it.

A new route is in these tests by itself. A new write also needs a line in `WRITES`.
"""

import re
import uuid
from datetime import UTC, datetime

from fastapi import FastAPI
from httpx import AsyncClient, Response

from tests.conftest import Api, SignUp
from tests.test_reviews import join
from tests.test_runs import FakeOllama, config, ollama, run, says
from tests.test_tools import with_tools
from tyrantera.harness.models import Evaluation
from tyrantera.harness.reviews import Review
from tyrantera.harness.runtime.engine import ApprovalEvent
from tyrantera.harness.runtime.runner import _Waiting
from tyrantera.identity.access import ROLE_PERMISSIONS, Permission
from tyrantera.identity.models import Role

__all__ = ["ollama"]

WS = "/v1/workspaces/{workspace_id}"
HARNESS = WS + "/harnesses/{harness_id}"
CASE = {"name": "Greets", "values": {"user_message": "Hi"}}
PLACED = {"stage": "staging", "revision": 2, "replaces": None}

# What each write takes, and a body it accepts.
WRITES: dict[tuple[str, str], tuple[Permission, dict | None]] = {
    ("PATCH", WS): (Permission.workspace_manage, {"name": "New"}),
    ("POST", WS + "/members"): (
        Permission.members_manage,
        {"email": "nobody@example.com", "role": "viewer"},
    ),
    ("PATCH", WS + "/members/{user_id}"): (Permission.members_manage, {"role": "viewer"}),
    ("DELETE", WS + "/members/{user_id}"): (Permission.members_manage, None),
    ("POST", WS + "/harnesses"): (Permission.harness_write, {"name": "New"}),
    ("PUT", HARNESS + "/project"): (Permission.projects_manage, {"project_id": None}),
    ("POST", WS + "/projects"): (Permission.projects_manage, {"name": "New"}),
    ("PATCH", WS + "/projects/{project_id}"): (Permission.projects_manage, {"name": "New"}),
    ("DELETE", WS + "/projects/{project_id}"): (Permission.projects_manage, None),
    ("PUT", WS + "/projects/{project_id}/members/{user_id}"): (
        Permission.projects_manage,
        {"role": "viewer"},
    ),
    ("DELETE", WS + "/projects/{project_id}/members/{user_id}"): (
        Permission.projects_manage,
        None,
    ),
    ("PATCH", HARNESS): (Permission.harness_write, {"name": "New"}),
    ("POST", HARNESS + "/archive"): (Permission.harness_archive, None),
    ("POST", HARNESS + "/unarchive"): (Permission.harness_archive, None),
    ("PUT", HARNESS + "/config"): (
        Permission.harness_write,
        {"base_revision": 1, "config": {}},
    ),
    ("POST", HARNESS + "/revisions/{number}/restore"): (
        Permission.harness_write,
        {"base_revision": 1},
    ),
    ("POST", WS + "/fragments"): (Permission.harness_write, {"name": "new", "text": "Hi"}),
    ("PATCH", WS + "/fragments/{name}"): (Permission.harness_write, {"description": "New"}),
    ("POST", WS + "/fragments/{name}/revisions"): (
        Permission.harness_write,
        {"base_revision": 1, "text": "New"},
    ),
    ("POST", HARNESS + "/runs"): (Permission.harness_run, {}),
    ("POST", WS + "/runs/{run_id}/approvals/{call_id}"): (
        Permission.harness_run,
        {"approved": True},
    ),
    ("POST", HARNESS + "/tools/{name}/test"): (Permission.harness_run, {"arguments": {}}),
    ("POST", WS + "/reviews/{review_id}"): (Permission.run_review, {"approved": True}),
    ("POST", HARNESS + "/test-sets"): (Permission.evaluation_write, {"name": "New"}),
    ("PATCH", HARNESS + "/test-sets/{set_id}"): (Permission.evaluation_write, {"name": "New"}),
    ("DELETE", HARNESS + "/test-sets/{set_id}"): (Permission.evaluation_write, None),
    ("POST", HARNESS + "/cases"): (Permission.evaluation_write, {"cases": [CASE]}),
    ("PUT", HARNESS + "/cases/{case_id}"): (Permission.evaluation_write, CASE),
    ("DELETE", HARNESS + "/cases/{case_id}"): (Permission.evaluation_write, None),
    ("POST", HARNESS + "/evaluations"): (Permission.harness_run, {}),
    ("POST", HARNESS + "/evaluations/{evaluation_id}/cancel"): (Permission.harness_run, None),
    ("POST", HARNESS + "/releases"): (Permission.release_staging, PLACED),
    ("POST", HARNESS + "/releases/rollback"): (
        Permission.release_production,
        {"revision": 1, "replaces": None},
    ),
    ("POST", HARNESS + "/releases/withdraw"): (
        Permission.release_staging,
        {"stage": "staging", "replaces": 2},
    ),
    ("POST", WS + "/credentials"): (
        Permission.credentials_manage,
        {"name": "new", "origin": "https://api.example.com", "secret": "12345678"},
    ),
    ("PUT", WS + "/credentials/{name}/secret"): (
        Permission.credentials_manage,
        {"secret": "12345678"},
    ),
    ("DELETE", WS + "/credentials/{name}"): (Permission.credentials_manage, None),
    ("PUT", WS + "/review-webhook"): (
        Permission.workspace_manage,
        {"kind": "slack", "url": "https://hooks.example.com/x"},
    ),
    # Before the test, so that nothing is stored by then and nothing is sent.
    ("DELETE", WS + "/review-webhook"): (Permission.workspace_manage, None),
    ("POST", WS + "/review-webhook/test"): (Permission.workspace_manage, None),
    ("POST", HARNESS + "/access-keys"): (
        Permission.release_staging,
        {"name": "App", "stage": "staging", "expires_in_days": None},
    ),
    ("DELETE", HARNESS + "/access-keys/{key_id}"): (Permission.release_staging, None),
}
QUERIES = {
    HARNESS + "/compare": {"before": 1, "after": 2},
    HARNESS + "/releases/readiness": {"stage": "staging", "revision": 1},
}
# Anyone may ask for these. A session is not looked at by the route that takes an access key.
WITHOUT_SESSION = {
    ("POST", "/v1/auth/register"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/auth/logout"),
    ("GET", "/v1/harness-config/schema"),
    ("GET", "/healthz"),
    ("GET", "/readyz"),
}


def routes(app: FastAPI) -> list[tuple[str, str]]:
    found = [(m.upper(), p) for p, item in app.openapi()["paths"].items() for m in item]
    assert len(found) > 60
    return found


def in_workspace(app: FastAPI) -> list[tuple[str, str]]:
    return [(m, p) for m, p in routes(app) if p.startswith(WS)]


def names(path: str) -> list[str]:
    return re.findall(r"{(\w+)}", path)


async def send(http: AsyncClient, method: str, path: str, ids: dict[str, object]) -> Response:
    filler = {n: "x" if n == "name" else 1 if n == "number" else uuid.uuid4() for n in names(path)}
    body = WRITES.get((method, path), (None, None))[1]
    url = path.format(**{**filler, **ids})
    return await http.request(method, url, json=body, params=QUERIES.get(path))


def said(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["message"]


async def test_every_write_is_in_the_table(app: FastAPI):
    assert {(m, p) for m, p in in_workspace(app) if m != "GET"} == set(WRITES)


async def test_nothing_answers_without_signing_in(app: FastAPI, client: AsyncClient, sign_up):
    ada = await sign_up("Ada")
    ids = {"workspace_id": ada.workspace_id}
    open_to_all = {
        route for route in routes(app) if (await send(client, *route, ids)).status_code != 401
    }
    assert open_to_all == WITHOUT_SESSION


async def test_a_workspace_does_not_exist_for_an_outsider(app: FastAPI, sign_up: SignUp):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    for workspace_id in (ada.workspace_id, uuid.uuid4()):
        for route in in_workspace(app):
            # The words are those of `require`, so no route gets here by finding nothing itself.
            answer = said(await send(eve.http, *route, {"workspace_id": workspace_id}))
            assert answer == (404, "Workspace not found."), route


async def test_each_role_can_write_only_what_it_may(app: FastAPI, sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    people = {Role.owner: ada}
    for role in Role:
        if role != Role.owner:
            people[role] = await sign_up(role)
            await join(ada, people[role], role)
    for role, person in people.items():
        for route, (permission, _) in WRITES.items():
            allowed = permission in ROLE_PERMISSIONS[role]
            # The role for a harness is only known when there is one. Where the answer should be no,
            # it is a real one, so that nothing but the role can be the reason.
            ids = {"workspace_id": ada.workspace_id}
            response = await send(
                person.http, *route, ids if allowed else {**ids, "harness_id": harness["id"]}
            )
            assert (response.status_code != 403) == allowed, (role, route, response.text)
            assert response.status_code not in (401, 500)
            if not allowed:
                assert response.json()["error"]["details"]["required_permission"] == permission


async def test_production_takes_more_than_staging(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    for role in (Role.admin, Role.developer, Role.operator):
        person = await sign_up(role)
        await join(ada, person, role)
        for path in ("/releases", "/releases/withdraw", "/access-keys"):
            body = {**(WRITES["POST", HARNESS + path][1] or {}), "stage": "production"}
            url = f"{ada.ws}/harnesses/{harness['id']}{path}"
            refused = (await person.http.post(url, json=body)).status_code == 403
            assert refused == (Permission.release_production not in ROLE_PERMISSIONS[role])


async def furnished(app: FastAPI, api: Api, ollama: FakeOllama) -> dict[str, object]:
    """One of everything that has an id, in this person's workspace."""
    ollama.script = [says("Hello")]
    order = {"name": "order", "description": "Look up", "handler": {"url": "https://a.example/x"}}
    _, result = await run(api, with_tools(order))
    [harness] = (await api.http.get(f"{api.ws}/harnesses")).json()["items"]
    url = f"{api.ws}/harnesses/{harness['id']}"
    await api.save(harness, config())

    async def add(path: str, body: dict) -> dict | list:
        response = await api.http.post(path, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    [case] = await add(f"{url}/cases", {"cases": [CASE]})
    key = await add(f"{url}/access-keys", WRITES["POST", HARNESS + "/access-keys"][1])
    await add(f"{url}/releases", PLACED)
    await add(f"{api.ws}/fragments", {"name": "order", "text": "Hi"})
    project = await add(f"{api.ws}/projects", {"name": "Orders"})
    secret = {"name": "order", "origin": "https://a.example", "secret": "12345678"}
    await add(f"{api.ws}/credentials", secret)

    workspace_id, harness_id = uuid.UUID(api.workspace_id), uuid.UUID(harness["id"])
    now, review_id, call_id = datetime.now(UTC), uuid.uuid4(), uuid.uuid4()
    run_id = uuid.UUID(result["run"]["id"])
    async with app.state.sessionmaker() as session:
        evaluation = Evaluation(
            id=uuid.uuid4(), workspace_id=workspace_id, harness_id=harness_id, revision=1,
            set_id=uuid.UUID(case["set_id"]), set_name="Main", user_id=uuid.UUID(api.me["id"]),
            status="running", started_at=now, heartbeat_at=now, owner=uuid.uuid4(),
        )  # fmt: skip
        session.add(evaluation)
        await session.commit()
    runner = app.state.runner
    question = ApprovalEvent(
        approval_id=review_id, escalated=True, policy="p", stage="output", detail="", reason="",
        text="",
    )  # fmt: skip
    runner.reviews._open[review_id] = Review(
        about=question, run_id=run_id, workspace_id=workspace_id, harness_id=harness_id,
        revision=1, stage=None, user_id=None, access_key_id=None, asked_at=now,
    )  # fmt: skip
    owner = uuid.UUID(api.me["id"])
    decided = runner.reviews._open[review_id].answer
    runner._waiting[call_id] = _Waiting(workspace_id, harness_id, run_id, owner, decided)
    return {
        "workspace_id": api.workspace_id,
        "harness_id": harness["id"],
        "user_id": api.me["id"],
        "number": 2,
        "name": "order",
        "project_id": project["id"],
        "run_id": run_id,
        "call_id": call_id,
        "review_id": review_id,
        "set_id": case["set_id"],
        "case_id": case["id"],
        "evaluation_id": evaluation.id,
        "key_id": key["key"]["id"],
    }


async def test_ids_of_another_workspace_lead_nowhere(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    theirs = await furnished(app, ada, ollama)
    try:
        mine = {"workspace_id": eve.workspace_id}
        own = await eve.create_harness(config=config())
        nested = [(m, p) for m, p in in_workspace(app) if len(names(p)) > 1]
        assert {n for _, p in nested for n in names(p)} == set(theirs)
        for route in nested:
            # Ada finds it, so what Eve gets below is about whose it is.
            if route[0] == "GET":
                found = await send(ada.http, *route, theirs)
                assert found.status_code == 200, (route, found.text)
            status, message = said(await send(eve.http, *route, {**theirs, **mine}))
            assert status == 404 and message != "Workspace not found.", route
            # With a harness of her own, only the last id is from elsewhere.
            if len(names(route[1])) > 2 or "harness_id" not in names(route[1]):
                ids = {**theirs, **mine, "harness_id": own["id"]}
                assert said(await send(eve.http, *route, ids))[0] == 404, route

        # Ids that are not in the path.
        url = f"{eve.ws}/harnesses/{own['id']}"
        for path, body in (
            ("/test-sets", {"name": "Copy", "copy_of": theirs["set_id"]}),
            ("/cases", {"set_id": theirs["set_id"], "cases": [CASE]}),
            ("/evaluations", {"set_id": theirs["set_id"]}),
        ):
            assert (await eve.http.post(url + path, json=body)).status_code == 404, path
        listed = await eve.http.get(f"{url}/cases", params={"set_id": theirs["set_id"]})
        assert listed.status_code == 404
        place = {"project_id": theirs["project_id"]}
        assert (await eve.http.put(f"{url}/project", json=place)).status_code == 404
        created = await eve.http.post(f"{eve.ws}/harnesses", json={"name": "New", **place})
        assert created.status_code == 404
        copy = [{"name": "order", "revision": 1, "text": "Hi"}]
        saved = await eve.save(own, config(instructions={"system": "x", "fragments": copy}))
        assert saved.json()["error"]["code"] == "fragment_mismatch"
    finally:
        app.state.runner.reviews._open.clear()
        app.state.runner._waiting.clear()
