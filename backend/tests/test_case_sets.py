"""Test sets: adding, copying, renaming and removing them, and evaluating one of them."""

import uuid

from tests.conftest import Api, SignUp
from tests.test_evaluations import add, case, evaluate, finished, start
from tests.test_runs import FakeOllama, config, ollama, says

__all__ = ["ollama"]


async def new_set(ada: Api, harness: dict, name: str, **body) -> dict:
    url = f"{ada.ws}/harnesses/{harness['id']}/test-sets"
    response = await ada.http.post(url, json={"name": name, **body})
    assert response.status_code == 201, response.text
    return response.json()


async def sets(ada: Api, harness: dict) -> dict[str, int]:
    response = await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/test-sets")
    return {s["name"]: s["cases"] for s in response.json()}


async def cases(ada: Api, harness: dict, **params) -> list[dict]:
    response = await ada.http.get(f"{ada.ws}/harnesses/{harness['id']}/cases", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_the_first_case_makes_a_set(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    assert (await sets(ada, harness), await cases(ada, harness)) == ({}, [])
    [one] = await add(ada, harness, case("One"))
    [two] = await add(ada, harness, case("Two"))
    assert one["set_id"] == two["set_id"]
    assert await sets(ada, harness) == {"Main": 2}


async def test_a_set_is_copied_renamed_and_removed(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    checks = [{"kind": "contains", "text": "hi"}]
    [first, _] = await add(ada, harness, case("One", tags=["smoke"], checks=checks), case("Two"))
    copy = await new_set(ada, harness, " Copy ", copy_of=first["set_id"])
    assert (copy["name"], copy["cases"]) == ("Copy", 2)
    [one, two] = await cases(ada, harness, set_id=copy["id"])
    assert (one["name"], one["tags"], two["name"]) == ("One", ["smoke"], "Two")
    assert one["checks"] == first["checks"]
    assert one["id"] != first["id"]

    url = f"{ada.ws}/harnesses/{harness['id']}/test-sets"
    taken = await ada.http.post(url, json={"name": "Main"})
    assert taken.json()["error"]["code"] == "name_taken"
    taken = await ada.http.patch(f"{url}/{copy['id']}", json={"name": "Main"})
    assert taken.json()["error"]["code"] == "name_taken"
    renamed = await ada.http.patch(f"{url}/{copy['id']}", json={"name": "Edge"})
    assert (renamed.json()["name"], renamed.json()["cases"]) == ("Edge", 2)
    assert (await ada.http.patch(f"{url}/{copy['id']}", json={"name": "Edge"})).status_code == 200
    assert (await ada.http.delete(f"{url}/{copy['id']}")).status_code == 204
    assert await sets(ada, harness) == {"Main": 2}


async def test_a_copy_is_recorded_and_holds_no_sensitive_value(sign_up: SignUp):
    ada = await sign_up("Ada")
    cfg = config() | {"instructions": {"variables": [{"name": "tier"}]}}
    harness = await ada.create_harness(config=cfg)
    values = {"user_message": "Hi", "tier": "gold"}
    [added] = await add(ada, harness, {"name": "One", "values": values})
    await new_set(ada, harness, "Copy", copy_of=added["set_id"])
    [event, *_] = (await ada.http.get(f"{ada.ws}/audit-events")).json()["items"]
    assert (event["action"], event["details"]) == ("test_set.added", {"set": "Copy", "cases": 1})

    # Marked as sensitive after the case was written. A copy would store the value once more.
    cfg["instructions"]["variables"][0]["sensitive"] = True
    assert (await ada.save(harness, cfg)).status_code == 200
    url = f"{ada.ws}/harnesses/{harness['id']}/test-sets"
    refused = await ada.http.post(url, json={"name": "Again", "copy_of": added["set_id"]})
    assert refused.json()["error"]["code"] == "sensitive_value"
    assert await sets(ada, harness) == {"Main": 1, "Copy": 1}


async def test_an_evaluation_says_how_its_set_changed_since(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    [one, two, three] = await add(ada, harness, case("One"), case("Two"), case("Three"))
    ollama.script = [says("Hi")] * 3
    ran = await evaluate(ada, harness)
    same = {"added": 0, "changed": 0, "removed": 0}
    assert ran["set_since"] == same

    url = f"{ada.ws}/harnesses/{harness['id']}"
    # Another name or tag asks the same thing.
    await ada.http.put(f"{url}/cases/{one['id']}", json=case("Uno", tags=["smoke"]))
    assert (await finished(ada, harness, ran["id"]))["set_since"] == same
    await ada.http.put(f"{url}/cases/{two['id']}", json=case("Two", "Bye"))
    await ada.http.delete(f"{url}/cases/{three['id']}")
    await add(ada, harness, case("Four"), case("Five"))
    await new_set(ada, harness, "Copy", copy_of=one["set_id"])
    since = (await finished(ada, harness, ran["id"]))["set_since"]
    assert since == {"added": 2, "changed": 1, "removed": 1}
    # A case that was changed back asks the same thing again.
    await ada.http.put(f"{url}/cases/{two['id']}", json=case("Two"))
    assert (await finished(ada, harness, ran["id"]))["set_since"]["changed"] == 0
    await ada.http.delete(f"{url}/test-sets/{one['set_id']}")
    assert (await finished(ada, harness, ran["id"]))["set_since"] is None


async def test_an_evaluation_runs_one_set_and_outlives_it(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    [main] = await add(ada, harness, case("In main"))
    edge = await new_set(ada, harness, "Edge")
    url = f"{ada.ws}/harnesses/{harness['id']}"
    empty = await start(ada, harness, set_id=edge["id"])
    assert empty.json()["error"]["code"] == "no_cases"
    body = {"set_id": edge["id"], "cases": [case("At the edge", tags=["odd", "odd"])]}
    await ada.http.post(f"{url}/cases", json=body)

    ollama.script = [says("Hi"), says("Hi")]
    started = (await start(ada, harness, set_id=edge["id"])).json()
    assert (started["set_name"], started["total"]) == ("Edge", 1)
    await finished(ada, harness, started["id"])
    # Without a set, the oldest one runs. Nothing in it was in the other.
    other = await evaluate(ada, harness, baseline=started["id"])
    assert other["set_id"] == main["set_id"]
    assert [r["change"] for r in other["results"]] == ["not_comparable"]

    await ada.http.delete(f"{url}/test-sets/{edge['id']}")
    kept = await finished(ada, harness, started["id"])
    assert (kept["set_name"], kept["results"][0]["case"]["tags"]) == ("Edge", ["odd"])


async def test_tags_do_not_change_what_a_case_asks(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    [added] = await add(ada, harness, case())
    ollama.script = [says("Hi"), says("Hi")]
    before = await evaluate(ada, harness)
    url = f"{ada.ws}/harnesses/{harness['id']}/cases/{added['id']}"
    tagged = await ada.http.put(url, json=case("Renamed", tags=["smoke"]))
    assert tagged.json()["tags"] == ["smoke"]
    after = await evaluate(ada, harness, baseline=before["id"])
    assert after["results"][0]["change"] == "same"


async def test_a_set_stays_within_its_harness_and_workspace(sign_up: SignUp):
    ada, eve = await sign_up("Ada"), await sign_up("Eve")
    harness = await ada.create_harness(config=config())
    [added] = await add(ada, harness, case())
    set_id = added["set_id"]
    another = await ada.create_harness(name="Another", config=config())
    theirs = await eve.create_harness(config=config())
    for who, target in ((ada, another), (eve, theirs)):
        base = f"{who.ws}/harnesses/{target['id']}"
        named = {"set_id": set_id}
        refused = [
            await who.http.get(f"{base}/cases", params=named),
            await who.http.post(f"{base}/cases", json={**named, "cases": [case()]}),
            await who.http.post(f"{base}/test-sets", json={"name": "x", "copy_of": set_id}),
            await who.http.patch(f"{base}/test-sets/{set_id}", json={"name": "x"}),
            await who.http.delete(f"{base}/test-sets/{set_id}"),
            await who.http.post(f"{base}/evaluations", json=named),
        ]
        assert [r.status_code for r in refused] == [404] * 6
    assert (await eve.http.get(f"{ada.ws}/harnesses/{harness['id']}/test-sets")).status_code == 404
    assert await sets(ada, harness) == {"Main": 1}
    missing = await start(ada, harness, set_id=str(uuid.uuid4()))
    assert missing.status_code == 404


async def test_a_harness_has_a_limited_number_of_sets(sign_up: SignUp):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=config())
    for n in range(20):
        await new_set(ada, harness, f"Set {n}")
    url = f"{ada.ws}/harnesses/{harness['id']}/test-sets"
    refused = await ada.http.post(url, json={"name": "One more"})
    assert refused.json()["error"]["code"] == "too_many_sets"
