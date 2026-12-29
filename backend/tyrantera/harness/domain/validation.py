"""Checks that need more than one field. Each finding names the module and path to fix.

Errors mean the harness cannot run as written. Warnings mean it can, but probably not as intended.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from jsonschema.exceptions import ValidationError
from pydantic import BaseModel

from tyrantera.harness.domain.budget import (
    Budget,
    call_cost,
    estimate,
    input_room,
    output_tokens,
    tokens_for,
)
from tyrantera.harness.domain.config import (
    JUDGED_KINDS,
    OWN_ADDRESS,
    Condition,
    ContextSourceKind,
    HarnessConfig,
    HttpHandler,
    ModelBinding,
    Module,
    Provider,
    Tool,
    Variable,
)
from tyrantera.harness.domain.json_schema import schema_error
from tyrantera.harness.domain.prompt import matches_type, render
from tyrantera.harness.domain.registry import API_LIMITS, LISTED_PROVIDERS, Lifecycle, find_model
from tyrantera.harness.domain.template import (
    BUILTIN_VARIABLES,
    fragment_uses,
    path_parameters,
    placeholders,
)


class Severity(StrEnum):
    error = "error"
    warning = "warning"


class Issue(BaseModel):
    module: Module
    path: str
    severity: Severity
    code: str
    message: str


class ModuleStatus(StrEnum):
    configured = "configured"
    default = "default"
    needs_attention = "needs_attention"
    invalid = "invalid"


def draft_budget(config: HarnessConfig) -> Budget:
    """The budget before any values are known, so it allows for every conditional instruction."""
    return estimate(config, render(config, {}, every_condition=True))


def validate(config: HarnessConfig) -> list[Issue]:
    return [
        *_instructions(config),
        *_context(config),
        *_models(config),
        *_tools(config),
        *_output(config),
        *_guardrails(config),
        *_reliability(config),
        *_limits(config),
        *_evaluation(config),
    ]


def module_statuses(config: HarnessConfig, issues: list[Issue]) -> dict[Module, ModuleStatus]:
    defaults = HarnessConfig()
    statuses: dict[Module, ModuleStatus] = {}
    for module in Module:
        severities = {i.severity for i in issues if i.module == module}
        if Severity.error in severities:
            statuses[module] = ModuleStatus.invalid
        elif Severity.warning in severities:
            statuses[module] = ModuleStatus.needs_attention
        elif getattr(config, module) == getattr(defaults, module):
            statuses[module] = ModuleStatus.default
        else:
            statuses[module] = ModuleStatus.configured
    return statuses


def _error(module: Module, path: str, code: str, message: str) -> Issue:
    return Issue(module=module, path=path, severity=Severity.error, code=code, message=message)


def _warning(module: Module, path: str, code: str, message: str) -> Issue:
    return Issue(module=module, path=path, severity=Severity.warning, code=code, message=message)


def _duplicates(module: Module, path: str, field: str, values: Iterable[str]) -> Iterator[Issue]:
    seen: Counter[str] = Counter()
    for index, value in enumerate(values):
        seen[value] += 1
        if seen[value] > 1:
            yield _error(
                module, f"{path}[{index}].{field}", "duplicate", f"“{value}” is already used."
            )


def _condition(
    module: Module, path: str, condition: Condition, declared: Mapping[str, Variable]
) -> Iterator[Issue]:
    variable = declared.get(condition.variable)
    if variable is None:
        yield _error(
            module,
            f"{path}.variable",
            "unknown_variable",
            f"“{condition.variable}” is not declared.",
        )
    ordered = condition.operator in ("greater_than", "less_than")
    if condition.operator == "in" and not isinstance(condition.value, list):
        yield _error(module, f"{path}.value", "value_type", "“in” needs a list of values.")
    elif ordered and not matches_type(condition.value, "number"):
        yield _error(module, f"{path}.value", "value_type", "This comparison needs a number.")
    elif variable is None:
        return
    elif ordered and variable.type != "number":
        yield _error(
            module, f"{path}.variable", "value_type", f"“{variable.name}” is not a number."
        )
    elif not ordered:
        expected = condition.value if condition.operator == "in" else [condition.value]
        if isinstance(expected, list) and not all(matches_type(v, variable.type) for v in expected):
            yield _error(
                module,
                f"{path}.value",
                "value_type",
                f"“{variable.name}” is a {variable.type}, so it can never equal this.",
            )


def _instructions(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.instructions
    ins = config.instructions
    if not ins.system.strip():
        yield _error(m, "instructions.system", "missing", "Write system instructions.")

    declared: dict[str, Variable] = {v.name: v for v in ins.variables}
    used: set[str] = set()
    for index, item in enumerate(ins.conditional):
        path = f"instructions.conditional[{index}]"
        used.add(item.when.variable)
        yield from _condition(m, f"{path}.when", item.when, declared)
        if not item.text.strip():
            yield _error(m, f"{path}.text", "missing", f"Write what “{item.id}” tells the model.")
    yield from _duplicates(m, "instructions.conditional", "id", (c.id for c in ins.conditional))

    fragments = {f.name for f in ins.fragments}
    uses: set[str] = set()
    for path, template in ins.templates():
        put_in = set(fragment_uses(template))
        uses |= put_in
        for name in sorted(put_in - fragments):
            yield _error(
                m,
                path,
                "fragment_missing",
                f"{{{{> {name}}}}} is used here but is not in the fragment list.",
            )
    yield from _duplicates(m, "instructions.fragments", "name", (f.name for f in ins.fragments))
    templates = list(ins.templates())
    for index, fragment in enumerate(ins.fragments):
        path = f"instructions.fragments[{index}]"
        templates.append((path, fragment.text))
        if fragment.name not in uses:
            yield _warning(m, path, "fragment_unused", f"No prompt uses “{fragment.name}”.")

    for path, template in templates:
        names, malformed = placeholders(template)
        used |= names
        for raw in malformed:
            yield _error(
                m,
                path,
                "placeholder_malformed",
                f"{raw} is not a variable. Use lowercase letters, digits and underscores.",
            )
        for name in sorted(names - declared.keys() - BUILTIN_VARIABLES):
            yield _error(
                m,
                path,
                "variable_undeclared",
                f"{{{{{name}}}}} is used here but is not in the variable list.",
            )
        for name in sorted(names & declared.keys()):
            if declared[name].sensitive:
                yield _error(
                    m,
                    path,
                    "variable_sensitive",
                    f"{{{{{name}}}}} is sensitive, so it cannot be sent to a model.",
                )

    yield from _duplicates(m, "instructions.variables", "name", (v.name for v in ins.variables))
    routed = {r.variable for r in config.models.rules}
    for index, v in enumerate(ins.variables):
        path = f"instructions.variables[{index}]"
        if v.name in BUILTIN_VARIABLES:
            yield _error(m, f"{path}.name", "reserved", f"“{v.name}” is a built-in name.")
        if v.default is not None and not matches_type(v.default, v.type):
            yield _error(
                m,
                f"{path}.default",
                "default_type",
                f"The default for “{v.name}” is not a {v.type}.",
            )
        if v.name not in used and v.name not in routed and not v.sensitive:
            yield _warning(
                m, path, "variable_unused", f"“{v.name}” is declared but nothing uses it."
            )


def _context(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.context
    sources = config.context.sources
    yield from _duplicates(m, "context.sources", "kind", (s.kind for s in sources))
    enabled = [s for s in sources if s.enabled]
    if not any(s.kind == ContextSourceKind.user_input for s in enabled):
        yield _error(m, "context.sources", "user_input_missing", "Turn on the user input source.")
    reserved = sum(s.max_tokens or 0 for s in enabled)
    if reserved > config.limits.max_input_tokens:
        yield _warning(
            m,
            "context.sources",
            "over_allocated",
            f"Sources can use {reserved:,} tokens, over the {config.limits.max_input_tokens:,} "
            "input limit. Low-priority sources will be cut.",
        )

    budget = draft_budget(config)
    if budget.remaining < 0:
        yield _warning(
            m,
            "context.sources",
            "fixed_over_limit",
            f"Instructions and definitions alone can reach about {budget.estimated_tokens:,} "
            f"tokens, over the {budget.input_limit:,} available for input.",
        )


def _models(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.models
    models = config.models
    if not models.bindings:
        yield _error(m, "models.bindings", "missing", "Add a model.")
    yield from _duplicates(m, "models.bindings", "id", (b.id for b in models.bindings))
    for index, binding in enumerate(models.bindings):
        requested = binding.parameters.max_output_tokens
        if requested is not None and requested > config.limits.max_output_tokens:
            yield _error(
                m,
                f"models.bindings[{index}].parameters.max_output_tokens",
                "over_limit",
                f"“{binding.id}” asks for {requested:,} output tokens, over the harness limit of "
                f"{config.limits.max_output_tokens:,}.",
            )
        if binding.prompt_cache and binding.provider != Provider.anthropic:
            yield _warning(
                m,
                f"models.bindings[{index}].prompt_cache",
                "setting_unused",
                "Only Claude has to be asked to cache, so this has no effect here.",
            )
        yield from _base_url(f"models.bindings[{index}]", binding)
        yield from _registry(config, f"models.bindings[{index}]", binding)

    if models.strategy == "ordered_fallback" and len(models.bindings) == 1:
        yield _warning(
            m, "models.bindings", "no_fallback", "Fallback is on, but there is no second model."
        )
    judges = {config.guardrails.judge, config.evaluation.judge}
    if models.strategy == "classified":
        yield from _classified(config, judges)
    elif models.categories or models.classifier is not None:
        yield _warning(
            m,
            "models.categories",
            "categories_unused",
            "Categories only count when a model sorts the requests.",
        )
    if models.strategy == "fixed" and any(b.id not in judges for b in models.bindings[1:]):
        yield _warning(
            m,
            "models.bindings",
            "binding_unused",
            "Only the first model answers with a fixed strategy.",
        )

    if models.by_fit:
        yield from _by_fit(config)

    if models.strategy != "rules":
        if models.rules:
            yield _warning(
                m, "models.rules", "rules_unused", "Rules only run with the rules strategy."
            )
        return
    if not models.rules:
        yield _error(m, "models.rules", "missing", "Add at least one routing rule.")
    ids = {b.id for b in models.bindings}
    declared = {v.name: v for v in config.instructions.variables}
    for index, rule in enumerate(models.rules):
        path = f"models.rules[{index}]"
        if rule.use not in ids:
            yield _error(m, f"{path}.use", "unknown_model", f"There is no model “{rule.use}”.")
        yield from _condition(m, path, rule, declared)


def _classified(config: HarnessConfig, judges: set[str | None]) -> Iterator[Issue]:
    m = Module.models
    models = config.models
    ids = {b.id for b in models.bindings}
    if models.classifier is None:
        yield _error(m, "models.classifier", "missing", "Choose the model that sorts requests.")
    elif models.classifier not in ids:
        message = f"There is no model “{models.classifier}”."
        yield _error(m, "models.classifier", "unknown_model", message)
    if len(models.categories) < 2:
        yield _error(m, "models.categories", "too_few", "Add at least two categories.")
    yield from _duplicates(m, "models.categories", "name", (c.name for c in models.categories))
    for index, category in enumerate(models.categories):
        path = f"models.categories[{index}]"
        if not category.description.strip():
            yield _error(
                m,
                f"{path}.description",
                "missing",
                f"Describe “{category.name}”. This is all the model that sorts has to go by.",
            )
        if category.use not in ids:
            message = f"There is no model “{category.use}”."
            yield _error(m, f"{path}.use", "unknown_model", message)
    if models.default_category is None:
        yield _error(
            m,
            "models.default_category",
            "missing",
            "Choose the category that counts when no other can be chosen.",
        )
    elif models.category(models.default_category) is None:
        yield _error(
            m,
            "models.default_category",
            "unknown_category",
            f"There is no category “{models.default_category}”.",
        )
    used = {c.use for c in models.categories}
    if len(models.categories) > 1 and len(used) == 1:
        yield _warning(
            m,
            "models.categories",
            "no_choice",
            "All categories use the same model, so sorting only costs time.",
        )
    for index, binding in enumerate(models.bindings):
        if models.categories and binding.id not in used | judges | {models.classifier}:
            yield _warning(
                m,
                f"models.bindings[{index}]",
                "binding_unused",
                f"No category uses “{binding.id}”.",
            )
    if config.limits.max_steps < 2:
        yield _error(
            Module.limits,
            "limits.max_steps",
            "no_step_left",
            "Sorting a request takes one model call, so allow at least two.",
        )


def _by_fit(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.models
    bindings = config.models.bindings
    if len(bindings) == 1:
        yield _warning(m, "models.bindings", "no_choice", "There is only one model to choose from.")
    by_price = config.models.strategy == "cheapest"
    priced = [b for b in bindings if by_price and call_cost(b, 0, 0) is not None]
    if by_price and len(bindings) > 1 and not priced:
        yield _warning(
            m,
            "models.bindings",
            "price_unknown",
            "No price is known for any of these models, so they are tried in the order listed.",
        )
    least = estimate(config, render(config, {})).estimated_tokens
    for index, binding in enumerate(bindings):
        path = f"models.bindings[{index}].model"
        needed, room = tokens_for(config, binding, least), input_room(config, binding)
        if needed > room:
            yield _warning(
                m,
                path,
                "never_fits",
                f"“{binding.id}” is never chosen. The instructions alone are about {needed:,} "
                f"tokens, and it may get {room:,}.",
            )
        elif priced and call_cost(binding, 0, 0) is None:
            yield _warning(
                m,
                path,
                "price_unknown",
                f"The price of “{binding.id}” is not known, so it is only tried after the models "
                "with a price.",
            )


def _base_url(path: str, binding: ModelBinding) -> Iterator[Issue]:
    def bad(code: str, message: str) -> Issue:
        return _error(Module.models, f"{path}.base_url", code, message)

    text = binding.base_url
    if text is None:
        return
    if binding.provider not in OWN_ADDRESS:
        yield bad("address_not_used", "This provider has an address of its own. Clear this one.")
        return
    try:
        url = urlsplit(text)
        host, _ = url.hostname, url.port
    except ValueError:
        host = None
    if host is None or url.scheme not in ("http", "https"):
        yield bad("url_invalid", "Write a full address that starts with https:// or http://.")
    elif not re.fullmatch(r"[A-Za-z0-9.-]+|[0-9A-Fa-f:.]+", host) or re.search(r"[\s\\{}]", text):
        yield bad("url_invalid", "This is not a plain web address.")
    elif "@" in url.netloc:
        yield bad("url_invalid", "Do not put a user name or password in the address.")
    elif "?" in text or "#" in text:
        yield bad("url_invalid", "Leave out everything from “?” or “#” on.")
    elif re.search(r"/(chat/completions|completions|responses|models)/*$", url.path):
        yield bad("url_invalid", "Stop at the part that ends in “/v1”. The rest is added.")


def _api_limits(path: str, binding: ModelBinding) -> Iterator[Issue]:
    """What can be said about a model that is not in the registry: what its API takes."""
    m = Module.models
    limits = API_LIMITS[binding.provider]
    for name, value in binding.parameters.model_dump().items():
        if value is not None and value != [] and name not in limits.parameters:
            yield _error(
                m,
                f"{path}.parameters.{name}",
                "parameter_unsupported",
                "This provider does not accept this parameter. Clear it.",
            )
    effort = binding.parameters.reasoning_effort
    if effort is not None and effort not in limits.efforts:
        yield _error(
            m,
            f"{path}.parameters.reasoning_effort",
            "effort_unsupported",
            f"This provider accepts {', '.join(limits.efforts)}.",
        )


def _registry(config: HarnessConfig, path: str, binding: ModelBinding) -> Iterator[Issue]:
    """Compare a binding with what the registry knows about its model."""
    m = Module.models
    spec = find_model(binding.provider, binding.model)
    if spec is None:
        yield from _api_limits(path, binding)
        if binding.provider in LISTED_PROVIDERS:
            yield _warning(
                m,
                f"{path}.model",
                "model_unknown",
                f"“{binding.model}” is not in the model registry. Check the spelling. Its limits, "
                "parameters and price are not known.",
            )
        return

    if spec.lifecycle == Lifecycle.retired:
        yield _error(
            m, f"{path}.model", "model_retired", f"{spec.name} was retired on {spec.retires_on}."
        )
    elif spec.lifecycle == Lifecycle.deprecated:
        when = f" and retires on {spec.retires_on}" if spec.retires_on else ""
        yield _warning(m, f"{path}.model", "model_deprecated", f"{spec.name} is deprecated{when}.")
    if spec.limited_access:
        yield _warning(
            m,
            f"{path}.model",
            "model_limited",
            f"{spec.name} only answers organisations its provider has approved.",
        )

    for name, value in binding.parameters.model_dump().items():
        if value is not None and value != [] and name not in spec.parameters:
            yield _error(
                m,
                f"{path}.parameters.{name}",
                "parameter_unsupported",
                f"{spec.name} does not accept this parameter. Clear it.",
            )
    effort = binding.parameters.reasoning_effort
    if effort is not None and spec.efforts and effort not in spec.efforts:
        yield _error(
            m,
            f"{path}.parameters.reasoning_effort",
            "effort_unsupported",
            f"{spec.name} accepts {', '.join(spec.efforts)}.",
        )

    output = output_tokens(config, binding)
    if output > spec.max_output_tokens:
        message = f"{spec.name} returns at most {spec.max_output_tokens:,} tokens."
        if binding.parameters.max_output_tokens is None:
            yield _error(Module.limits, "limits.max_output_tokens", "over_model_output", message)
        else:
            yield _error(m, f"{path}.parameters.max_output_tokens", "over_model_output", message)
    elif spec.max_input_tokens and config.limits.max_input_tokens > spec.max_input_tokens:
        yield _warning(
            Module.limits,
            "limits.max_input_tokens",
            "over_context_window",
            f"{spec.name} takes at most {spec.max_input_tokens:,} input tokens.",
        )
    elif config.limits.max_input_tokens + output > spec.context_window:
        yield _warning(
            Module.limits,
            "limits.max_input_tokens",
            "over_context_window",
            f"Input and output limits together pass the {spec.context_window:,} tokens "
            f"{spec.name} can hold.",
        )


def _remote_refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            yield ref
        for child in node.values():
            yield from _remote_refs(child)
    elif isinstance(node, list):
        for child in node:
            yield from _remote_refs(child)


# Checking a schema takes longer than all other checks together, and most are checked again and
# again as they were. Only hashes of valid ones are kept, so this stays small.
_MOST_VALID = 10_000
_valid: set[bytes] = set()


def _schema_error(schema: dict[str, Any]) -> ValidationError | None:
    key = hashlib.sha256(json.dumps(schema).encode()).digest()
    if key in _valid:
        return None
    wrong = schema_error(schema)
    if wrong is None:
        if len(_valid) >= _MOST_VALID:
            _valid.clear()
        _valid.add(key)
    return wrong


def _json_schema(module: Module, path: str, schema: dict[str, Any]) -> Iterator[Issue]:
    try:
        wrong = _schema_error(schema)
    except RecursionError:
        yield _error(module, path, "schema_too_deep", "The schema is nested too deeply to check.")
        return
    if wrong is not None:
        where = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in wrong.absolute_path)
        yield _error(
            module, path + where, "schema_invalid", f"Not valid JSON Schema: {wrong.message[:300]}"
        )
        return
    for ref in _remote_refs(schema):
        # The server never fetches schemas, so a remote reference could not be resolved.
        yield _error(
            module, path, "schema_remote_ref", f"Remote reference {ref[:200]} is not allowed."
        )


def _tools(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.tools
    tools = config.tools.items
    yield from _duplicates(m, "tools.items", "name", (t.name for t in tools))
    for index, tool in enumerate(tools):
        path = f"tools.items[{index}]"
        if not tool.description.strip():
            yield _warning(
                m,
                f"{path}.description",
                "description_missing",
                f"Describe “{tool.name}” so the model knows when to call it.",
            )
        if tool.input_schema.get("type") != "object":
            yield _error(
                m, f"{path}.input_schema.type", "not_object", "Tool input must be an object schema."
            )
        yield from _json_schema(m, f"{path}.input_schema", tool.input_schema)
        if tool.output_schema is not None:
            yield from _json_schema(m, f"{path}.output_schema", tool.output_schema)
        if tool.effect == "consequential" and tool.approval == "never":
            yield _error(
                m,
                f"{path}.approval",
                "approval_required",
                f"“{tool.name}” is consequential, so it needs approval.",
            )
        if tool.max_attempts > 1 and tool.effect != "read" and not tool.idempotent:
            yield _error(
                m,
                f"{path}.max_attempts",
                "unsafe_retry",
                f"“{tool.name}” changes data. Mark it idempotent before retrying it.",
            )
        if tool.handler is not None:
            yield from _handler(tool, tool.handler, f"{path}.handler")
        if tool.timeout_seconds > config.limits.max_wall_clock_seconds:
            yield _warning(
                m,
                f"{path}.timeout_seconds",
                "over_deadline",
                f"“{tool.name}” can outlast the whole run.",
            )


def _handler(tool: Tool, handler: HttpHandler, path: str) -> Iterator[Issue]:
    m = Module.tools

    def bad_url(message: str) -> Issue:
        return _error(m, f"{path}.url", "url_invalid", message)

    try:
        url = urlsplit(handler.url)
        host, _ = url.hostname, url.port
    except ValueError:
        yield bad_url("This is not a web address.")
        return
    if url.scheme not in ("http", "https") or not host:
        yield bad_url("Write a full address that starts with https:// or http://.")
        return
    if not re.fullmatch(r"[A-Za-z0-9.-]+|[0-9A-Fa-f:.]+", host):
        yield bad_url("The host has to be a plain name, without anything to fill in.")
    if "@" in url.netloc:
        yield bad_url("Do not put a user name or password in the address.")
    if "{" in url.query or url.fragment:
        yield bad_url("Only the path can be filled in. Other arguments are sent for you.")
    if re.search(r"[\s\\]", handler.url):
        yield bad_url("An address cannot contain spaces or backslashes.")
    required = tool.input_schema.get("required")
    for name in path_parameters(url.path):
        if not isinstance(required, list) or name not in required:
            yield bad_url(f"Make “{name}” a required input, because the address needs it.")
    if handler.method == "DELETE" and tool.effect == "read":
        yield _error(
            m, f"{path}.method", "effect_mismatch", "DELETE changes data. Change what it does."
        )
    elif handler.method != "GET" and tool.effect == "read":
        yield _warning(
            m,
            f"{path}.method",
            "effect_mismatch",
            f"“{tool.name}” says it only reads data, but {handler.method} usually changes it.",
        )


def _output(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.output
    out = config.output
    if out.format == "text":
        if out.json_schema is not None:
            yield _warning(
                m, "output.json_schema", "schema_unused", "The schema only applies to JSON output."
            )
        return
    if out.json_schema is None:
        yield _error(m, "output.json_schema", "missing", "JSON output needs a schema.")
    else:
        yield from _json_schema(m, "output.json_schema", out.json_schema)
    if out.on_invalid == "retry_with_feedback" and out.max_repair_attempts == 0:
        yield _error(
            m, "output.max_repair_attempts", "no_attempts", "Allow at least one repair attempt."
        )
    models = config.models
    answering = models.sorted_to() if models.strategy == "classified" else models.bindings
    if out.on_invalid == "fallback_model" and len(answering) < 2:
        yield _error(m, "output.on_invalid", "no_fallback", "Add a second model to fall back to.")


# The setting each kind of policy reads. Kinds that are missing have none.
_POLICY_SETTING = {
    "personal_information": "personal_data",
    "prohibited_content": "terms",
    "domain_restriction": "topics",
    "required_citations": "min_citations",
}
_NEEDS_SETTING = {
    "terms": "List the words or phrases to look for.",
    "topics": "List the subjects that are allowed.",
}
_OUTPUT_ONLY = {
    "required_citations": "Citations can only be checked on output.",
    "unsupported_claims": "Claims can only be checked on output.",
}
_COMES_IN = "Only what comes in can try to steer the model, so this cannot check the response."
_CAN_REDACT = ("personal_information", "secret_leakage", "prohibited_content")


def _guardrails(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.guardrails
    policies = config.guardrails.policies
    yield from _duplicates(m, "guardrails.policies", "id", (p.id for p in policies))
    judge = config.guardrails.judge
    if judge is not None and all(b.id != judge for b in config.models.bindings):
        yield _error(m, "guardrails.judge", "unknown_model", f"There is no model “{judge}”.")
    elif judge is None and any(p.enabled and p.kind in JUDGED_KINDS for p in policies):
        yield _error(m, "guardrails.judge", "missing", "Choose the model that judges.")
    for index, policy in enumerate(policies):
        path = f"guardrails.policies[{index}]"
        if policy.kind in _OUTPUT_ONLY and policy.stage != "output":
            yield _error(m, f"{path}.stage", "stage_mismatch", _OUTPUT_ONLY[policy.kind])
        if policy.kind == "prompt_injection" and policy.stage == "output":
            yield _error(m, f"{path}.stage", "stage_mismatch", _COMES_IN)
        if policy.enforcement == "redact" and policy.kind not in _CAN_REDACT:
            yield _error(
                m,
                f"{path}.enforcement",
                "nothing_to_redact",
                "This kind of policy does not find specific text, so it cannot redact.",
            )
        used = _POLICY_SETTING.get(policy.kind)
        if used in _NEEDS_SETTING and not getattr(policy.settings, used):
            yield _error(m, f"{path}.settings.{used}", "missing", _NEEDS_SETTING[used])
        for name in sorted(policy.settings.model_dump(exclude_defaults=True)):
            if name != used:
                yield _warning(
                    m,
                    f"{path}.settings.{name}",
                    "setting_unused",
                    f"“{name}” has no effect on this kind of policy.",
                )


def _evaluation(config: HarnessConfig) -> Iterator[Issue]:
    judge = config.evaluation.judge
    if judge is not None and all(b.id != judge for b in config.models.bindings):
        yield _error(
            Module.evaluation, "evaluation.judge", "unknown_model", f"There is no model “{judge}”."
        )


def _reliability(config: HarnessConfig) -> Iterator[Issue]:
    m = Module.reliability
    rel = config.reliability
    if rel.initial_backoff_ms > rel.max_backoff_ms:
        yield _error(
            m,
            "reliability.initial_backoff_ms",
            "backoff_order",
            "The first backoff is longer than the maximum.",
        )
    if rel.attempt_timeout_seconds > config.limits.max_wall_clock_seconds:
        yield _warning(
            m,
            "reliability.attempt_timeout_seconds",
            "over_deadline",
            "One attempt can outlast the whole run, so retries may never start.",
        )


def _limits(config: HarnessConfig) -> Iterator[Issue]:
    unpriced = [b.id for b in config.models.bindings if find_model(b.provider, b.model) is None]
    if config.limits.max_cost_usd is not None and unpriced:
        yield _warning(
            Module.limits,
            "limits.max_cost_usd",
            "cost_unknown",
            f"The price of “{unpriced[0]}” is not known, so this cap cannot stop it.",
        )
    if config.limits.max_tool_calls == 0 and any(t.enabled for t in config.tools.items):
        yield _error(
            Module.limits,
            "limits.max_tool_calls",
            "tools_blocked",
            "Tools are enabled, but the limit allows no tool calls.",
        )
