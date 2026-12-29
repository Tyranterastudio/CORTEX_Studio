"""Moving revisions to staging and production, what stops them, and going back."""

import asyncio
import json

import httpx
import pytest

from tests.conftest import Api, SignUp
from tests.test_evaluations import add, case, finished, start
from tests.test_runs import FakeOllama, config, ollama, says

__all__ = ["ollama"]

BARS = {"min_pass_rate": 1, "max_regressions": 0}


def version(system: str, **evaluation) -> dict:
    return config(evaluation=evaluation) | {"instructions": {"system": system}}


async def post(ada: Api, harness: dict, what: str = "", **body) -> httpx.Response:
    url = f"{ada.ws}/harnesses/{harness['id']}/releases{what}"
    return await ada.http.post(url, json=body)


async def state(ada: Api, harness: dict) -> dict:
    return (await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/releases")).json()


async def ready(ada: Api, harness: dict, revision: int, stage: str = "production") -> dict:
    url = f"{ada.ws}/harnesses/{harness['id']}/releases/readiness"
    response = await ada.http.get(url, params={"stage": stage, "revision": revision})
    assert response.status_code == 200, response.text
    return response.json()


async def to(ada: Api, harness: dict, stage: str, revision: int, **body) -> httpx.Response:
    replaces = (await state(ada, harness))[stage]
    named = {"stage": stage, "revision": revision, "replaces": replaces}
    return await post(ada, harness, **named, **body)


async def release(ada: Api, harness: dict, revision: int) -> None:
    for stage in ("staging", "production"):
        response = await to(ada, harness, stage, revision)
        assert response.status_code == 201, response.text


async def evaluated(ada: Api, harness: dict, ollama: FakeOllama, revision: int, *said: str) -> dict:
    ollama.script = [says(text) for text in said]
    started = await start(ada, harness, revision=revision)
    assert started.status_code == 202, started.text
    return await finished(ada, harness, started.json()["id"])


async def two_revisions(ada: Api, **bars) -> dict:
    harness = await ada.create_harness(config=version("One.", **bars))
    return (await ada.save(harness, version("Two.", **bars))).json()


async def test_a_revision_goes_through_staging_to_production(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada)
    first = await to(ada, harness, "production", 1)
    assert first.json()["error"]["code"] == "not_ready"
    assert "not in staging" in first.json()["error"]["message"]
    await release(ada, harness, 1)
    done = await to(ada, harness, "staging", 2, note=" Shorter ")
    assert (done.json()["replaced"], done.json()["note"]) == (1, "Shorter")
    now = await state(ada, harness)
    assert (now["staging"], now["production"], now["earlier"]) == (2, 1, [])
    assert [(h["number"], h["stage"], h["revision"]) for h in now["history"]] == [
        (3, "staging", 2),
        (2, "production", 1),
        (1, "staging", 1),
    ]
    assert now["history"][0]["user_name"] == "Ada"
    again = await to(ada, harness, "staging", 2)
    assert again.json()["error"]["code"] == "already_there"
    audit = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    assert audit[0]["action"] == "release.promoted"
    assert audit[0]["details"] == {"stage": "staging", "revision": 2, "replaced": 1}


async def test_release_bars_stand_before_production(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada, **BARS)
    await add(ada, harness, case(checks=[{"kind": "contains", "text": "yes"}]))
    await to(ada, harness, "staging", 1)
    assert "has not been evaluated" in (await ready(ada, harness, 1))["problems"][0]

    await evaluated(ada, harness, ollama, 1, "no")
    refused = await to(ada, harness, "production", 1)
    assert "misses a release bar on “Main”" in refused.json()["error"]["message"]
    # Only the latest evaluation counts. The first in production has nothing to regress from.
    passed = await evaluated(ada, harness, ollama, 1, "yes")
    now = await ready(ada, harness, 1)
    assert now["problems"] == []
    assert now["evidence"][0]["set_since"] == {"added": 0, "changed": 0, "removed": 0}
    # A case added since is shown and written down, and holds nothing back.
    [later] = await add(ada, harness, case("Later"))
    moved = await to(ada, harness, "production", 1)
    assert moved.status_code == 201, moved.text
    [evidence] = moved.json()["evidence"]
    assert (evidence["evaluation_id"], evidence["passed"]) == (passed["id"], 1)
    assert evidence["set_since"] == {"added": 1, "changed": 0, "removed": 0}
    await ada.http.delete(f"{ada.ws}/harnesses/{harness['id']}/cases/{later['id']}")
    [kept] = (await state(ada, harness))["history"][0]["evidence"]
    assert kept["set_since"]["added"] == 1

    await to(ada, harness, "staging", 2)
    before = await evaluated(ada, harness, ollama, 2, "yes")
    assert (await ready(ada, harness, 2))["evidence"][0]["baseline_id"] == passed["id"]
    assert (await to(ada, harness, "production", 2)).status_code == 201
    assert before["results"][0]["status"] == "passed"


async def test_every_evaluated_set_counts_and_regressions_need_a_baseline(
    sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada, max_regressions=0)
    [added] = await add(ada, harness, case(checks=[{"kind": "contains", "text": "yes"}]))
    await to(ada, harness, "staging", 1)
    await evaluated(ada, harness, ollama, 1, "yes")
    assert (await to(ada, harness, "production", 1)).status_code == 201

    sets = f"{ada.ws}/harnesses/{harness['id']}/test-sets"
    body = {"name": "Second", "copy_of": added["set_id"]}
    second = (await ada.http.post(sets, json=body)).json()
    await to(ada, harness, "staging", 2)
    await evaluated(ada, harness, ollama, 2, "yes")
    assert (await ready(ada, harness, 2))["problems"] == []
    ollama.script = [says("yes")]
    started = await start(ada, harness, revision=2, set_id=second["id"])
    await finished(ada, harness, started.json()["id"])
    [problem] = (await ready(ada, harness, 2))["problems"]
    assert "Regressions on “Second” are not known. Evaluate revision 1" in problem
    # Emptying production first is no way around it.
    await post(ada, harness, "/withdraw", stage="production", replaces=1)
    assert (await ready(ada, harness, 2))["problems"] == [problem]
    # A set that is gone no longer counts.
    await ada.http.delete(f"{sets}/{second['id']}")
    assert (await ready(ada, harness, 2))["problems"] == []


async def test_production_goes_back_and_can_be_emptied(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    never = await post(ada, harness, "/rollback", revision=2, replaces=1)
    assert never.json()["error"]["code"] == "never_released"
    await release(ada, harness, 2)
    assert (await state(ada, harness))["earlier"] == [1]
    back = await post(ada, harness, "/rollback", revision=1, replaces=2, note="Too slow")
    assert (back.json()["kind"], back.json()["replaced"]) == ("rolled_back", 2)
    now = await state(ada, harness)
    assert (now["production"], now["staging"], now["earlier"]) == (1, 2, [2])

    archived = await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/archive")
    assert archived.json()["error"]["code"] == "in_production"
    gone = await post(ada, harness, "/withdraw", stage="production", replaces=1)
    assert (gone.json()["kind"], gone.json()["revision"]) == ("withdrawn", None)
    empty = await post(ada, harness, "/withdraw", stage="production", replaces=None)
    assert empty.json()["error"]["code"] == "stage_empty"
    assert (await post(ada, harness, "/rollback", revision=1, replaces=None)).status_code == 201
    await post(ada, harness, "/withdraw", stage="production", replaces=1)
    assert (await ada.http.post(f"{ada.ws}/harnesses/{harness['id']}/archive")).status_code == 200


async def test_two_changes_at_once_do_not_both_win(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada)
    both = await asyncio.gather(
        post(ada, harness, stage="staging", revision=1, replaces=None),
        post(ada, harness, stage="staging", revision=2, replaces=None),
    )
    assert sorted(r.status_code for r in both) == [201, 409]
    lost = next(r for r in both if r.status_code == 409).json()["error"]
    assert (lost["code"], lost["details"]["revision"] in (1, 2)) == ("stage_changed", True)


async def test_what_cannot_run_is_not_released(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    refused = await to(ada, harness, "staging", 1)
    assert refused.json()["error"]["code"] == "not_ready"
    assert (await state(ada, harness))["history"] == []


async def test_a_stage_is_run_by_name(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada)
    url = f"{ada.ws}/harnesses/{harness['id']}/runs"
    asked = {"stage": "production", "values": {"user_message": "Hi"}}
    assert (await ada.http.post(url, json=asked)).status_code == 404
    assert (await ada.http.post(url, json={**asked, "revision": 1})).status_code == 422
    await release(ada, harness, 1)
    ollama.script = [says("Hello")]
    lines = (await ada.http.post(url, json=asked)).text.splitlines()
    run = json.loads(lines[-1])["run"]
    assert (run["revision"], run["stage"], run["status"]) == (1, "production", "completed")
    assert "One." in json.dumps(ollama.asked[0]["messages"])


@pytest.mark.parametrize(
    ("role", "staging", "production"),
    [("admin", 201, 201), ("operator", 201, 201), ("developer", 201, 403), ("evaluator", 403, 403)],
)
async def test_who_may_release(sign_up: SignUp, role: str, staging: int, production: int):
    ada, bob = await sign_up("ada"), await sign_up("bob")
    harness = await two_revisions(ada)
    await release(ada, harness, 1)
    await ada.http.post(f"{ada.ws}/members", json={"email": "bob@example.com", "role": role})
    bob.ws = ada.ws
    changes = {"stage": "staging", "revision": 2, "replaces": 1}
    assert (await post(bob, harness, **changes)).status_code == staging
    if staging != 201:
        await to(ada, harness, "staging", 2)
    changes["stage"] = "production"
    assert (await post(bob, harness, **changes)).status_code == production
    if production != 201:
        await to(ada, harness, "production", 2)
    emptied = await post(bob, harness, "/withdraw", stage="production", replaces=2)
    assert emptied.status_code == production
    if production != 201:
        back = await post(bob, harness, "/rollback", revision=1, replaces=2)
        assert back.status_code == 403


async def test_releases_stay_in_their_workspace(sign_up: SignUp):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness = await two_revisions(ada)
    eve_ws, eve.ws = eve.ws, ada.ws
    body = {"stage": "staging", "revision": 1, "replaces": None}
    assert (await post(eve, harness, **body)).status_code == 404
    eve.ws = eve_ws
    assert (await post(eve, harness, **body)).status_code == 404
    assert (await state(eve, harness))["error"]["code"] == "not_found"
