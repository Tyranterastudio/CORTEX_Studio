"""Having a model sort requests into categories, which decide the model that answers."""

import json

import httpx
import pytest
from pydantic import TypeAdapter

from tests.conftest import SignUp
from tests.test_cheapest import HAIKU, LOCAL, LUNA, OPUS, OWN, codes
from tests.test_evaluations import add, case, evaluate
from tests.test_guardrails import policy
from tests.test_judgement import verdict
from tests.test_model_apis import SAYS, api_server, with_key
from tests.test_runs import SCHEMA, FakeOllama, config, ndjson, ollama, run, says
from tyrantera.harness.domain.budget import call_cost, input_room
from tyrantera.harness.domain.config import Category, HarnessConfig, load_config
from tyrantera.harness.domain.diff import diff
from tyrantera.harness.domain.validation import draft_budget, validate
from tyrantera.harness.runtime import classify
from tyrantera.harness.runtime.engine import Step
from tyrantera.harness.runtime.prepare import candidates, reachable
from tyrantera.harness.runtime.trace import spans

__all__ = ["api_server", "ollama"]

CATEGORIES = [
    {"name": "simple", "description": "Greetings and short questions.", "use": "small"},
    {"name": "complex", "description": "Anything that takes several steps.", "use": "large"},
]


def sorting(**modules) -> dict:
    """`tiny` sorts, `small` and `large` answer, and `spare` has no part in it."""
    models = modules.pop("models", {})
    cfg = config(("tiny", "small", "large", "spare"), "classified", **modules)
    for b in cfg["models"]["bindings"]:
        b["id"] = b["model"]
    cfg["models"] |= {
        "classifier": "tiny",
        "categories": CATEGORIES,
        "default_category": "complex",
        **models,
    }
    return cfg


def picks(category: str, sure: bool = True) -> httpx.Response:
    return says(json.dumps({"category": category, "sure": sure}))


def asked(fake: FakeOllama) -> list[str]:
    return [a["model"] for a in fake.asked]


def steps(result: dict, kind: str) -> list[dict]:
    return [s for s in result["run"]["steps"] if s["type"] == kind]


def tree(result: dict) -> list[tuple[str, str | None, bool]]:
    parsed = TypeAdapter(list[Step]).validate_python(result["run"]["steps"])
    return [(s.kind, s.name, s.failed) for s in spans(parsed, result["run"]["duration_ms"])]


async def test_the_category_decides_who_answers(sign_up: SignUp, ollama: FakeOllama):
    ollama.script = [picks("simple"), says("Hello there")]
    events, result = await run(
        await sign_up("Ada"), sorting(), history=[{"role": "user", "text": "Earlier"}]
    )
    assert (result["output"], result["run"]["model"]) == ("Hello there", "small")
    assert asked(ollama) == ["tiny", "small"]
    question = ollama.asked[0]
    assert question["format"] == classify.answer_schema([Category(**c) for c in CATEGORIES])
    rules, request = question["messages"]
    assert '- "simple": Greetings and short questions.' in rules["content"]
    assert json.loads(request["content"]) == {
        "user_message": "Hello",
        "earlier_turns": [{"role": "user", "text": "Earlier"}],
    }
    states = [s["state"] for s in steps(result, "stage")]
    assert states == ["assembling_context", "classifying", "routing", "running", "completed"]
    [found] = steps(result, "category")
    assert (found["category"], found["by_default"], found["classifier"]) == (
        "simple",
        False,
        "tiny",
    )
    [routing] = [s for s in steps(result, "stage") if s["state"] == "routing"]
    assert routing["detail"] == (
        "small: “simple” uses small. If it fails, large answers, as for “complex”."
    )
    assert ("classify", "simple", False) in tree(result)
    # Its call counts like any other, and its words are never shown as the answer.
    assert (result["run"]["model_calls"], result["run"]["input_tokens"]) == (2, 40)
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "Hello there"


@pytest.mark.parametrize(
    ("answer", "kind", "said"),
    [
        (picks("simple", sure=False), None, "tiny was not sure, so the default category counts."),
        (picks("admin"), "output_invalid", "tiny gave no usable answer"),
        (says('{"category": "simple"}'), "output_invalid", "tiny gave no usable answer"),
        (says("simple"), "output_invalid", "tiny gave no usable answer"),
        (ndjson({"error": "gone"}, status=404), "model_missing", "tiny gave no usable answer"),
    ],
)
async def test_without_a_choice_the_default_counts_and_the_run_says_why(
    sign_up: SignUp, ollama: FakeOllama, answer: httpx.Response, kind: str | None, said: str
):
    ollama.script = [answer, says("Yes")]
    _, result = await run(await sign_up("Ada"), sorting())
    assert (result["output"], result["run"]["model"]) == ("Yes", "large")
    [found] = steps(result, "category")
    assert (found["category"], found["by_default"]) == ("complex", True)
    assert found["detail"].startswith(said)
    failures = [(s["model"], s["kind"], s["then"]) for s in steps(result, "failure")]
    assert failures == ([("tiny", kind, "default")] if kind else [])
    # What it wrote can quote the request, so it is not stored.
    assert "admin" not in json.dumps(result["run"])
    assert (("classify", None, True) in tree(result)) == bool(kind)
    assert ("classify", "complex", False) in tree(result)


async def test_the_classifier_is_tried_again_and_then_left_alone(
    sign_up: SignUp, ollama: FakeOllama
):
    down = httpx.ConnectError("down")
    ollama.script = [down, picks("simple"), says("Yes")]
    ada = await sign_up("Ada")
    _, result = await run(ada, sorting())
    assert [s["then"] for s in steps(result, "failure")] == ["retry"]
    assert result["run"]["model"] == "small"
    # Five failures in a row open its circuit, so then it is not called at all.
    for calls in (3, 2, 0):
        ollama.script = [*[down] * calls, says("Yes")]
        _, result = await run(ada, sorting())
        assert (result["output"], result["run"]["model"]) == ("Yes", "large")
        assert steps(result, "failure")[-1]["then"] == "default"
        assert not ollama.script
    assert [s["kind"] for s in steps(result, "failure")] == ["circuit_open"]
    assert ("classify", None, True) in tree(result)
    assert ("context", None, False) in tree(result)


async def test_when_the_chosen_model_fails_the_default_one_answers(
    sign_up: SignUp, ollama: FakeOllama
):
    ada = await sign_up("Ada")
    gone = ndjson({"error": "gone"}, status=404)
    ollama.script = [picks("simple"), gone, says("Yes")]
    _, result = await run(ada, sorting())
    assert (result["output"], result["run"]["model"]) == ("Yes", "large")
    assert [(s["model"], s["then"]) for s in steps(result, "failure")] == [("small", "fallback")]
    # Nothing stands in for the default itself.
    ollama.script = [picks("complex"), gone]
    _, result = await run(ada, sorting())
    assert result["run"]["error_code"] == "model_missing"
    assert asked(ollama) == ["tiny", "small", "large", "tiny", "large"]


async def test_an_answer_against_the_schema_can_go_to_the_default_too(
    sign_up: SignUp, ollama: FakeOllama
):
    output = {"format": "json", "json_schema": SCHEMA, "on_invalid": "fallback_model"}
    ollama.script = [picks("simple"), says("no"), says('{"answer": "yes"}')]
    _, result = await run(await sign_up("Ada"), sorting(output=output))
    assert result["run"]["model"] == "large"


@pytest.mark.parametrize("judged", [True, False])
async def test_a_blocked_request_never_reaches_the_classifier(
    sign_up: SignUp, ollama: FakeOllama, judged: bool
):
    kind = "prompt_injection" if judged else "secret_leakage"
    guardrails = {"policies": [{**policy(kind, "input"), "id": "p"}], "judge": "spare"}
    ollama.script = [verdict(True)] if judged else []
    _, result = await run(
        await sign_up("Ada"),
        sorting(guardrails=guardrails),
        values={"user_message": "password: hunter2hunter2"},
    )
    assert result["run"]["error_code"] == "policy_blocked"
    assert asked(ollama) == (["spare"] if judged else [])


async def test_the_classifier_sees_what_the_policies_and_the_author_left(
    sign_up: SignUp, ollama: FakeOllama
):
    redacts = policy("personal_information", "input", "redact")
    cfg = sorting(guardrails={"policies": [{**redacts, "id": "p"}]})
    cfg["instructions"]["variables"] = [
        {"name": "tier"},
        {"name": "pin", "sensitive": True, "required": False},
    ]
    values = {"user_message": "I am ada@example.com", "tier": "gold", "pin": "1234"}
    ollama.script = [picks("simple"), says("Yes")]
    await run(await sign_up("Ada"), cfg, values=values)
    sent = ollama.asked[0]["messages"][1]["content"]
    assert "ada@example.com" not in sent and "1234" not in sent
    assert json.loads(sent)["values"] == {"tier": "gold"}


async def test_its_call_counts_towards_the_limits(sign_up: SignUp, api_server):
    ada = await with_key(sign_up, "openai")
    models = [{**b, "credential": "key"} for b in (LUNA, {**LUNA, "id": "other"})]
    cfg = sorting(limits={"max_output_tokens": 1_000, "max_cost_usd": 0.000001})
    cfg["models"] |= {
        "bindings": models,
        "classifier": models[0]["id"],
        "categories": [
            {**c, "use": b["id"]} for c, b in zip(CATEGORIES, reversed(models), strict=True)
        ],
    }
    _, result = await run(ada, cfg)
    assert result["run"]["error_code"] == "cost_limit"
    assert not api_server.asked

    cfg["limits"]["max_cost_usd"] = 1
    api_server.script = [SAYS["openai"]('{"category": "simple", "sure": true}')]
    api_server.script.append(SAYS["openai"]("Yes"))
    _, result = await run(ada, cfg)
    assert (result["output"], result["run"]["model_calls"]) == ("Yes", 2)
    assert result["run"]["cost_usd"] > 0


async def test_steps_run_out_for_a_classifier_that_is_tried_again(
    sign_up: SignUp, ollama: FakeOllama
):
    ollama.script = [httpx.ConnectError("down")] * 2
    _, result = await run(await sign_up("Ada"), sorting(limits={"max_steps": 2}))
    assert result["run"]["error_code"] == "step_limit"


async def test_a_person_can_pick_the_model_without_the_classifier(
    sign_up: SignUp, ollama: FakeOllama
):
    ollama.script = [says("Yes")]
    _, result = await run(await sign_up("Ada"), sorting(), model="spare")
    assert asked(ollama) == ["spare"]
    assert not steps(result, "category")


async def test_test_cases_are_sorted_too(sign_up: SignUp, ollama: FakeOllama):
    ada = await sign_up("Ada")
    harness = await ada.create_harness(config=sorting())
    await add(ada, harness, case("One"), case("Two"))
    ollama.script = [picks("simple"), says("Hello Ada"), picks("complex"), says("Hello Ada")]
    report = await evaluate(ada, harness)
    assert [r["model"] for r in report["results"]] == ["small", "large"]
    assert [s["category"] for s in report["results"][0]["steps"] if s["type"] == "category"] == [
        "simple"
    ]


def parsed(**modules) -> HarnessConfig:
    return HarnessConfig.model_validate(sorting(**modules))


def test_only_the_models_that_have_a_part_need_to_work():
    config = parsed()
    assert [i for i, _ in reachable(config)] == [0, 1, 2]
    assert [i for i, _ in reachable(config, only="spare")] == [3]
    assert candidates(config, {}, 10) == ([], "")
    assert [b.id for b in candidates(config, {}, 10, only="spare")[0]] == ["spare"]


def test_what_cannot_work_is_said():
    unused = {("models.bindings[3]", "binding_unused")}
    assert codes(parsed()) == unused
    assert codes(parsed(guardrails={"judge": "spare"})) == set()
    assert codes(parsed(models={"classifier": None, "default_category": None})) == unused | {
        ("models.bindings[0]", "binding_unused"),
        ("models.classifier", "missing"),
        ("models.default_category", "missing"),
    }
    wrong = [{"name": "a", "use": "nope"}, {**CATEGORIES[0], "name": "a"}]
    found = codes(parsed(models={"classifier": "x", "categories": wrong, "default_category": "b"}))
    assert found >= {
        ("models.classifier", "unknown_model"),
        ("models.categories[0].use", "unknown_model"),
        ("models.categories[0].description", "missing"),
        ("models.categories[1].name", "duplicate"),
        ("models.default_category", "unknown_category"),
    }
    assert ("models.categories", "too_few") in codes(parsed(models={"categories": CATEGORIES[:1]}))
    alike = [{**c, "use": "small"} for c in CATEGORIES]
    config = parsed(models={"categories": alike}, output={"format": "json", "json_schema": SCHEMA})
    assert ("models.categories", "no_choice") in codes(config)
    config.output.on_invalid = "fallback_model"
    assert "output.on_invalid" in {i.path for i in validate(config)}
    assert ("models.categories", "categories_unused") in codes(
        parsed(models={"strategy": "ordered_fallback"})
    )
    assert "no_step_left" in {i.code for i in validate(parsed(limits={"max_steps": 1}))}


def test_the_request_is_sized_so_that_any_category_can_take_it():
    def sized(*bindings: dict) -> HarnessConfig:
        categories = [{**c, "use": b["id"]} for c, b in zip(CATEGORIES, bindings[-2:], strict=True)]
        return parsed(
            models={"bindings": list(bindings), "categories": categories},
            limits={"max_input_tokens": 500_000},
        )

    for models in ([LUNA, OPUS, HAIKU], [LUNA, HAIKU, OPUS]):
        config = sized(*models)
        by_id = {b.id: b for b in config.models.bindings}
        haiku, opus = by_id[HAIKU["id"]], by_id[OPUS["id"]]
        assert draft_budget(config).input_limit == input_room(config, haiku) == 195_904
        # Whichever is listed first, the cost is that of the dearest.
        dearest = call_cost(opus, input_room(config, opus), 4_096)
        assert draft_budget(config).max_call_cost_usd == dearest
    assert draft_budget(sized(LUNA, OWN, LOCAL)).max_call_cost_usd is None


def test_older_configurations_load_as_they_were():
    stored = HarnessConfig().canonical()
    for name in ("classifier", "categories", "default_category"):
        del stored["models"][name]
    assert load_config(stored) == HarnessConfig()


def test_a_changed_category_is_compared_by_name():
    before = parsed().canonical()
    after = parsed(models={"categories": [CATEGORIES[1], {**CATEGORIES[0], "use": "large"}]})
    paths = [c.path for c in diff(before, after.canonical())]
    assert paths == ["models.categories[simple].use", "models.categories"]
