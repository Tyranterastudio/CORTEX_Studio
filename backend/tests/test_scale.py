"""What is asked of the database and the processor, so that pages stay fast as a workspace grows."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event

from tests.conftest import SignUp
from tests.test_evaluations import add, case
from tests.test_releases import evaluated, ready, release, to, two_revisions
from tests.test_runs import FakeOllama, ollama
from tyrantera.app import create_app
from tyrantera.core.config import Settings
from tyrantera.core.logging import request_id
from tyrantera.harness.domain import validation
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.domain.validation import validate

__all__ = ["ollama"]


@pytest.fixture
def asked(app: FastAPI) -> Iterator[list[str]]:
    """The statements that requests send to the database, without those of the server's own work."""
    engine = app.state.sessionmaker.kw["bind"].sync_engine
    statements: list[str] = []

    def keep(_conn, _cursor, statement: str, *_: object) -> None:
        if request_id.get():
            statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", keep)
    yield statements
    event.remove(engine, "before_cursor_execute", keep)


async def test_lists_take_as_many_queries_however_long_they_are(sign_up: SignUp, asked: list[str]):
    ada = await sign_up("Ada")
    paths = ("harnesses", "fragments", "credentials", "audit-events", "overview")

    async def counts() -> list[int]:
        found = []
        for path in paths:
            asked.clear()
            assert (await ada.http.get(f"{ada.ws}/{path}")).status_code == 200
            found.append(len(asked))
        return found

    async def add_some(names: str) -> None:
        for name in names:
            await ada.create_harness(name)
            body = {"name": name, "text": "Be brief."}
            assert (await ada.http.post(f"{ada.ws}/fragments", json=body)).status_code == 201

    await add_some("a")
    before = await counts()
    assert all(before)
    await add_some("bcde")
    assert await counts() == before


async def test_fragments_are_not_looked_for_in_every_old_revision(
    sign_up: SignUp, asked: list[str]
):
    """Filtering on the configuration makes Postgres unpack that of every revision first."""
    ada = await sign_up("Ada")
    asked.clear()
    await ada.http.get(f"{ada.ws}/fragments")
    [query] = [q for q in asked if "harness_revisions.config" in q]
    assert "harness_revisions.config" not in query.split(" WHERE ")[1]


async def test_release_checks_do_not_read_the_responses(
    sign_up: SignUp, ollama: FakeOllama, asked: list[str]
):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada, max_regressions=0)
    await add(ada, harness, case())
    await evaluated(ada, harness, ollama, 1, "yes")
    await release(ada, harness, 1)
    await evaluated(ada, harness, ollama, 2, "yes")
    await to(ada, harness, "staging", 2)
    asked.clear()
    assert (await ready(ada, harness, 2))["problems"] == []
    queries = [q for q in asked if "FROM evaluation_results" in q]
    # Whether the test set changed is compared inside the database, which returns only counts.
    [since] = [q for q in queries if "FULL OUTER JOIN" in q]
    assert since.split("FROM")[0].count("count(*)") == 3
    scores = [q for q in queries if q != since]
    assert len(scores) == 2
    for text in ("output,", "steps", "case_content", "checks"):
        assert not any(f"evaluation_results.{text}" in q for q in scores)
    for text in ("output", "steps", "checks"):
        assert f"evaluation_results.{text}" not in since


async def test_listing_evaluations_counts_only_those_it_shows(
    sign_up: SignUp, ollama: FakeOllama, asked: list[str]
):
    ada = await sign_up("Ada")
    harness = await two_revisions(ada)
    await add(ada, harness, case())
    await evaluated(ada, harness, ollama, 1, "yes")
    latest = await evaluated(ada, harness, ollama, 2, "yes")
    asked.clear()
    url = f"{ada.ws}/harnesses/{harness['id']}/evaluations"
    [only] = (await ada.http.get(url, params={"limit": 1})).json()
    assert (only["id"], only["total"], only["passed"]) == (latest["id"], 1, 1)
    # The limit is inside, before the results are joined and counted.
    assert "LIMIT" in asked[-1].split(" GROUP BY ")[0]


async def test_usage_reads_the_steps_where_workers_can_share_them(
    sign_up: SignUp, asked: list[str]
):
    ada = await sign_up("Ada")
    harness = await ada.create_harness()
    asked.clear()
    await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/usage")
    with_percentiles = [q for q in asked if "percentile_disc" in q]
    assert with_percentiles and not any("harness_runs.steps" in q for q in with_percentiles)
    assert len([q for q in asked if "harness_runs.steps" in q]) == 1


def test_a_schema_is_checked_once(monkeypatch: pytest.MonkeyPatch):
    checked: list[object] = []
    check = validation.schema_error

    def count(schema: dict) -> object:
        checked.append(schema)
        return check(schema)

    monkeypatch.setattr(validation, "schema_error", count)

    def config(schema: dict) -> HarnessConfig:
        return HarnessConfig.model_validate({"output": {"format": "json", "json_schema": schema}})

    good = {"type": "object", "title": "Only in this test"}
    first = validate(config(good))
    assert validate(config(dict(good))) == first
    assert len(checked) == 1
    bad = {"type": "nothing"}
    for _ in range(2):
        assert "schema_invalid" in [i.code for i in validate(config(bad))]


async def test_the_frontend_is_sent_compressed(settings: Settings, tmp_path: Path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index.js").write_bytes(b"const a = 1;\n" * 1_000)
    app = create_app(settings.model_copy(update={"static_dir": tmp_path}))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        sent = await http.get("/assets/index.js")
    assert sent.headers["content-encoding"] == "gzip"
    assert len(sent.text) == 13_000
