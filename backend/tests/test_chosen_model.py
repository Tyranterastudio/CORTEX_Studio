"""Runs that a person starts on one model of a revision, as a comparison of models does."""

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import Api, SignUp
from tests.test_runs import SCHEMA, FakeOllama, config, ndjson, ollama, run, says
from tyrantera.harness.domain.config import HarnessConfig
from tyrantera.harness.runtime.prepare import candidates, reachable, run_blockers

__all__ = ["ollama"]


async def start(api: Api, harness: dict, **body) -> httpx.Response:
    given = {"values": {"user_message": "Hello"}, **body}
    return await api.http.post(f"{api.ws}/harnesses/{harness['id']}/runs", json=given)


@pytest.mark.parametrize("strategy", ["fixed", "ordered_fallback", "rules"])
async def test_the_chosen_model_answers_and_the_trace_says_who_chose(
    sign_up: SignUp, ollama: FakeOllama, strategy: str
):
    ollama.script = [says("From b")]
    cfg = config(("a", "b", "c"), strategy)
    if strategy == "rules":
        cfg["instructions"]["variables"] = [{"name": "tier"}]
        rule = {"variable": "tier", "operator": "equals", "value": "gold", "use": "m2"}
        cfg["models"]["rules"] = [rule]
    values = {"user_message": "Hello"} | ({"tier": "gold"} if strategy == "rules" else {})
    _, result = await run(await sign_up("Ada"), cfg, values=values, model="m1")
    assert (result["output"], result["run"]["model"]) == ("From b", "b")
    assert [a["model"] for a in ollama.asked] == ["b"]
    [routing] = [s for s in result["run"]["steps"] if s.get("state") == "routing"]
    assert routing["detail"] == (
        "b: picked by the person who started the run, without routing or fallback."
    )


async def test_a_chosen_model_never_falls_back(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    ollama.script = [ndjson({"error": "gone"}, status=404)]
    _, result = await run(ada, config(("a", "b"), "ordered_fallback"), model="m0")
    assert result["run"]["error_code"] == "model_missing"
    assert [s["then"] for s in result["run"]["steps"] if s["type"] == "failure"] == ["stop"]

    ollama.script = [says("not json")]
    output = {"format": "json", "json_schema": SCHEMA, "on_invalid": "fallback_model"}
    _, result = await run(ada, config(("a", "b"), output=output), model="m0")
    assert result["run"]["error_code"] == "output_invalid"
    assert [a["model"] for a in ollama.asked] == ["a", "a"]


async def test_a_model_has_to_be_in_the_revision(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config(("a",)))
    assert (await ada.save(harness, config(("a", "b")))).is_success
    # Revision 1 does not have the model that revision 2 added.
    refused = await start(ada, harness, model="m1", revision=1)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "model_unknown")
    assert "Revision 1 has no model called “m1”" in refused.json()["error"]["message"]
    # A stage runs what its revision chooses.
    assert (await start(ada, harness, model="m0", stage="production")).status_code == 422
    assert not ollama.asked
    ollama.script = [says("Yes")]
    assert (await start(ada, harness, model="m1", revision=2)).status_code == 200


async def test_choosing_a_model_needs_the_role_to_run(sign_up: SignUp, ollama: FakeOllama):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness = await ada.create_harness(config=config(("a", "b")))
    eve.ws = ada.ws
    assert (await start(eve, harness, model="m1")).status_code == 404
    member = {"email": "eve@example.com", "role": "viewer"}
    assert (await ada.http.post(f"{ada.ws}/members", json=member)).is_success
    assert (await start(eve, harness, model="m1")).status_code == 403
    assert not ollama.asked
    url = f"{ada.ws}/members/{eve.me['id']}"
    changed = await ada.http.patch(url, json={"role": "evaluator"})
    assert changed.is_success, changed.text
    ollama.script = [says("Yes")]
    assert (await start(eve, harness, model="m1")).status_code == 200


async def test_a_model_that_cannot_be_called_is_refused_or_named(
    sign_up: SignUp, ollama: FakeOllama, app: FastAPI, monkeypatch: pytest.MonkeyPatch
):
    ada = await sign_up("Ada")
    cfg = config(("a", "b", "c"))
    cfg["models"]["bindings"][1] |= {"provider": "openai"}
    cfg["models"]["bindings"][2] |= {"provider": "openai", "credential": "gone"}
    harness = await ada.create_harness(config=cfg)
    # A normal run never calls the second or third model, so what they lack is only said here.
    for model, code in (("m1", "credential_missing"), ("m2", "credential_not_usable")):
        refused = (await start(ada, harness, model=model)).json()["error"]
        assert refused["code"] == "not_runnable"
        assert [d["code"] for d in refused["details"]] == [code]
    assert not ollama.asked

    monkeypatch.setattr(app.state.runner, "with_keys", {})
    cfg["models"]["bindings"][1] = {
        "id": "m1", "provider": "self_hosted", "model": "b", "base_url": "https://models.example/v1"
    }  # fmt: skip
    _, result = await run(ada, cfg, model="m1")
    assert result["output"] is None
    assert "this server has its provider turned off" in result["run"]["error_message"]


def test_only_the_chosen_model_and_the_judge_have_to_work():
    cfg = config(("a", "b", "c"))
    cfg["models"]["bindings"][0] |= {"provider": "openai"}
    policy = {"id": "p", "kind": "prompt_injection", "stage": "input"}
    cfg["guardrails"] = {"policies": [policy], "judge": "m2"}
    harness = HarnessConfig.model_validate(cfg)
    assert [index for index, _ in reachable(harness, only="m1")] == [1, 2]
    assert run_blockers(harness, only="m1") == []
    assert [i.code for i in run_blockers(harness)] == ["credential_missing"]
    assert [b.id for b in candidates(harness, {}, 10, only="m1")[0]] == ["m1"]
