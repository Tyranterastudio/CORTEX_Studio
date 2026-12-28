import pytest
from pydantic import ValidationError

from tyrantera.harness.domain.config import HarnessConfig, Module, load_config
from tyrantera.harness.domain.diff import diff
from tyrantera.harness.domain.pipeline import describe
from tyrantera.harness.domain.template import placeholders
from tyrantera.harness.domain.validation import module_statuses, validate

MODEL = {"id": "main", "provider": "anthropic", "model": "claude-opus-5-6"}
READY = {"instructions": {"system": "Help."}, "models": {"bindings": [MODEL]}}


def codes(config: dict) -> set[tuple[str, str]]:
    return {(i.path, i.code) for i in validate(HarnessConfig.model_validate(config))}


def ready(**modules: dict) -> dict:
    return {**READY, **modules}


def test_empty_config_is_a_valid_draft_that_cannot_run():
    assert codes({}) == {("instructions.system", "missing"), ("models.bindings", "missing")}


def test_minimal_ready_config_has_no_issues():
    assert codes(READY) == set()


@pytest.mark.parametrize(
    "bad",
    [
        {"unknown": 1},
        {"schema_version": 1},
        {"instructions": {"variables": [{"name": "Not Valid"}]}},
        {"models": {"bindings": [{**MODEL, "parameters": {"temperature": 3}}]}},
        {"limits": {"max_steps": 0}},
        {"limits": {"max_cost_usd": float("nan")}},
        {"behaviour": {"languages": ["English"]}},
    ],
)
def test_structure_is_strict(bad: dict):
    with pytest.raises(ValidationError):
        HarnessConfig.model_validate(bad)


def test_placeholders():
    names, malformed = placeholders("{{ a }} {{b_1}} {{Bad Name}} {{}} { {c} }")
    assert names == {"a", "b_1"}
    assert malformed == ["{{Bad Name}}", "{{}}"]


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            {"instructions": {"system": "Hi {{who}}"}},
            ("instructions.system", "variable_undeclared"),
        ),
        (
            {"instructions": {"system": "Hi {{Who?}}"}},
            ("instructions.system", "placeholder_malformed"),
        ),
        (
            {
                "instructions": {
                    "system": "{{key}}",
                    "variables": [{"name": "key", "sensitive": True}],
                }
            },
            ("instructions.system", "variable_sensitive"),
        ),
        (
            {"instructions": {"system": "x", "variables": [{"name": "user_message"}]}},
            ("instructions.variables[0].name", "reserved"),
        ),
        (
            {
                "instructions": {
                    "system": "{{n}}",
                    "variables": [{"name": "n", "type": "number", "default": True}],
                }
            },
            ("instructions.variables[0].default", "default_type"),
        ),
        (
            {"instructions": {"system": "{{a}}", "variables": [{"name": "a"}, {"name": "a"}]}},
            ("instructions.variables[1].name", "duplicate"),
        ),
        ({"context": {"sources": []}}, ("context.sources", "user_input_missing")),
        (
            {"models": {"strategy": "ordered_fallback", "bindings": [MODEL]}},
            ("models.bindings", "no_fallback"),
        ),
        (
            {
                "models": {
                    "strategy": "rules",
                    "bindings": [MODEL],
                    "rules": [{"variable": "x", "operator": "equals", "value": 1, "use": "gone"}],
                }
            },
            ("models.rules[0].use", "unknown_model"),
        ),
        (
            {"models": {"bindings": [{**MODEL, "parameters": {"max_output_tokens": 9999}}]}},
            ("models.bindings[0].parameters.max_output_tokens", "over_limit"),
        ),
        (
            {"tools": {"items": [{"name": "refund", "effect": "consequential"}]}},
            ("tools.items[0].approval", "approval_required"),
        ),
        (
            {"tools": {"items": [{"name": "save", "effect": "write", "max_attempts": 3}]}},
            ("tools.items[0].max_attempts", "unsafe_retry"),
        ),
        (
            {"tools": {"items": [{"name": "t", "input_schema": {"type": "nope"}}]}},
            ("tools.items[0].input_schema.type", "schema_invalid"),
        ),
        (
            {
                "output": {
                    "format": "json",
                    "json_schema": {"properties": {"a": {"$ref": "http://169.254.169.254/"}}},
                }
            },
            ("output.json_schema", "schema_remote_ref"),
        ),
        ({"output": {"format": "json"}}, ("output.json_schema", "missing")),
        (
            {"reliability": {"initial_backoff_ms": 9000}},
            ("reliability.initial_backoff_ms", "backoff_order"),
        ),
        (
            {"limits": {"max_tool_calls": 0}, "tools": {"items": [{"name": "t"}]}},
            ("limits.max_tool_calls", "tools_blocked"),
        ),
    ],
)
def test_semantic_rules(config: dict, expected: tuple[str, str]):
    assert expected in codes(ready(**config))


def test_module_status():
    config = HarnessConfig.model_validate(
        {
            "instructions": {"system": "Hi", "variables": [{"name": "spare"}]},
            "limits": {"max_steps": 3},
        }
    )
    statuses = module_statuses(config, validate(config))
    assert statuses[Module.instructions] == "needs_attention"
    assert statuses[Module.models] == "invalid"
    assert statuses[Module.limits] == "configured"
    assert statuses[Module.tools] == "default"


def test_pipeline_only_shows_stages_that_would_run():
    stages = {s.id: s for s in describe(HarnessConfig.model_validate(READY))}
    assert stages["model"].summary == "claude-opus-5-6"
    assert stages["tools"].mode == stages["output"].mode == stages["input_policies"].mode == "off"
    with_tool = HarnessConfig.model_validate(ready(tools={"items": [{"name": "t"}]}))
    assert {s.id: s for s in describe(with_tool)}["tools"].mode == "conditional"


def test_diff_matches_list_entries_by_key():
    before = HarnessConfig.model_validate(
        {"instructions": {"system": "a", "variables": [{"name": "x"}, {"name": "y"}]}}
    )
    after = HarnessConfig.model_validate(
        {
            "instructions": {
                "system": "b",
                "variables": [{"name": "new"}, {"name": "y", "required": False}],
            }
        }
    )
    changes = {(c.path, c.kind) for c in diff(before.canonical(), after.canonical())}
    assert changes == {
        ("instructions.system", "changed"),
        ("instructions.variables[x]", "removed"),
        ("instructions.variables[new]", "added"),
        ("instructions.variables[y].required", "changed"),
    }


def test_diff_reports_reordering():
    def config(*ids: str) -> dict:
        return HarnessConfig.model_validate(
            {"models": {"bindings": [{**MODEL, "id": i} for i in ids]}}
        ).canonical()

    (change,) = diff(config("a", "b"), config("b", "a"))
    assert (change.path, change.kind) == ("models.bindings", "reordered")


def test_load_rejects_unknown_schema_version():
    with pytest.raises(ValueError, match="schema_version"):
        load_config({"schema_version": 99})


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ({"kind": "prohibited_content"}, ("settings.terms", "missing")),
        ({"kind": "domain_restriction"}, ("settings.topics", "missing")),
        ({"kind": "unsupported_claims"}, ("stage", "stage_mismatch")),
        ({"kind": "prompt_injection", "stage": "output"}, ("stage", "stage_mismatch")),
        (
            {"kind": "prompt_injection", "enforcement": "redact"},
            ("enforcement", "nothing_to_redact"),
        ),
        (
            {"kind": "secret_leakage", "settings": {"terms": ["x"]}},
            ("settings.terms", "setting_unused"),
        ),
        ({"kind": "personal_information", "settings": {"personal_data": ["email"]}}, None),
    ],
)
def test_guardrail_settings(policy: dict, expected: tuple[str, str] | None):
    config = HarnessConfig.model_validate(
        {
            "guardrails": {"policies": [{"id": "p", "stage": "input", **policy}], "judge": "m"},
            "models": {"bindings": [{**MODEL, "id": "m"}]},
        }
    )
    found = [(i.path, i.code) for i in validate(config) if i.module == "guardrails"]
    assert found == ([(f"guardrails.policies[0].{expected[0]}", expected[1])] if expected else [])


def test_version_1_configs_are_upgraded_without_changing_the_stored_copy():
    policy = {"id": "p", "kind": "prompt_injection", "stage": "input"}
    stored = {
        "schema_version": 1,
        "guardrails": {"policies": [{**policy, "settings": {"anything": 1}}]},
    }
    loaded = load_config(stored)
    assert loaded.schema_version == 2
    assert loaded.guardrails.policies[0].settings.terms == []
    assert stored["guardrails"]["policies"][0]["settings"] == {"anything": 1}
    assert load_config({"schema_version": 1}) == HarnessConfig()
