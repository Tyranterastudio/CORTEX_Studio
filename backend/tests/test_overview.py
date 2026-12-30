"""The front page: what a workspace's harnesses did, for whoever may see them."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from sqlalchemy import update

from tests.conftest import Api, SignUp
from tests.test_evaluations import add, case
from tests.test_projects import add_project
from tests.test_releases import evaluated, release
from tests.test_reviews import join
from tests.test_runs import FakeOllama, config, ollama, says
from tests.test_traces import go
from tyrantera.harness.models import HarnessRun

__all__ = ["ollama"]


async def overview(api: Api, ws: str | None = None, **params: object) -> dict:
    response = await api.http.get(f"{ws or api.ws}/overview", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_an_empty_workspace_has_nothing_done(sign_up: SignUp):
    found = await overview(await sign_up("Ada"))
    assert found["setup"] == dict.fromkeys(("harness", "run", "evaluation", "release"), False)
    assert (found["usage"]["runs"], found["usage"]["cost_usd"], found["kept_days"]) == (
        0,
        None,
        None,
    )
    assert len(found["usage"]["days"]) == 7
    assert found["harnesses"] == found["latest_runs"] == found["evaluations"] == []


async def test_it_adds_up_the_runs_of_every_harness(
    app: FastAPI, sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    busy = await ada.create_harness("Busy", config=config())
    quiet = await ada.create_harness("Quiet", config=config(observability={"retention_days": 14}))
    ollama.script = [says("1"), says("2"), RuntimeError("boom"), says("4")]
    runs = [await go(ada, harness) for harness in (busy, busy, busy, quiet)]
    old = datetime.now(UTC) - timedelta(days=10)
    async with app.state.sessionmaker() as session:
        for run, values in (
            (runs[0], {"duration_ms": 10, "cost_usd": 0.25}),
            (runs[1], {"duration_ms": 30, "cost_usd": 0.5}),
            (runs[3], {"started_at": old}),
        ):
            key = uuid.UUID(run["id"])
            await session.execute(update(HarnessRun).where(HarnessRun.id == key).values(**values))
        await session.commit()

    week = await overview(ada)
    assert (week["usage"]["runs"], week["usage"]["completed"]) == (3, 2)
    assert week["usage"]["cost_usd"] == week["usage"]["days"][-1]["cost_usd"] == 0.75
    assert week["usage"]["days"][-1]["tokens"] == week["usage"]["input_tokens"] + 10
    model = week["usage"]["models"][0]
    assert (model["p50_duration_ms"], model["p95_duration_ms"]) == (10, 30)
    assert [(h["name"], h["runs"], h["completed"]) for h in week["harnesses"]] == [
        ("Busy", 3, 2),
        ("Quiet", 0, 0),
    ]
    assert week["harnesses"][0]["p95_duration_ms"] == 30
    assert [r["id"] for r in week["latest_runs"]] == [r["id"] for r in runs[2::-1]]
    assert week["kept_days"] == 14
    assert (await overview(ada, days=30))["usage"]["runs"] == 4


async def test_it_shows_the_latest_score_and_what_production_runs(
    sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    await add(ada, harness, case("One"))
    await evaluated(ada, harness, ollama, 1, "Hi")
    await release(ada, harness, 1)
    found = await overview(ada)
    assert found["setup"]["evaluation"] and found["setup"]["release"]
    assert [(e["passed"], e["total"]) for e in found["evaluations"]] == [(1, 1)]
    assert found["harnesses"][0]["production_revision"] == 1
    # An evaluation is no use of the harness.
    assert found["usage"]["runs"] == 0


async def test_it_leaves_out_what_someone_may_not_see(sign_up: SignUp, ollama: FakeOllama):
    ada, bob, eve = [await sign_up(name) for name in ("Ada", "Bob", "Eve")]
    await join(ada, bob, "viewer")
    project = await add_project(ada, private=True)
    hidden = await ada.create_harness("Hidden", config=config(), project_id=project)
    shown = await ada.create_harness("Shown", config=config())
    ollama.script = [says("1"), says("2"), says("3")]
    for harness in (hidden, hidden, shown):
        await go(ada, harness)

    assert (await overview(ada))["usage"]["runs"] == 3
    assert (await overview(ada, project_id=project))["usage"]["runs"] == 2
    theirs = await overview(bob, ada.ws)
    assert theirs["usage"]["runs"] == 1
    assert "Hidden" not in str(theirs)
    of_project = await bob.http.get(f"{ada.ws}/overview", params={"project_id": project})
    assert of_project.status_code == 404
    assert (await eve.http.get(f"{ada.ws}/overview")).status_code == 404

    archived = await ada.http.post(f"{ada.ws}/harnesses/{shown['id']}/archive")
    assert archived.status_code == 200
    assert (await overview(bob, ada.ws))["usage"]["runs"] == 0
