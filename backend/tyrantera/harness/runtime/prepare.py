"""Everything decided before a model is called: can this harness run, on what text, and where."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, JsonValue

from tyrantera.core.errors import Invalid
from tyrantera.harness.domain.budget import estimate
from tyrantera.harness.domain.condition import effective_value, matches
from tyrantera.harness.domain.config import (
    JUDGED_KINDS,
    OWN_ADDRESS,
    ContextSourceKind,
    HarnessConfig,
    JsonObject,
    ModelBinding,
    Module,
    Provider,
    Text,
)
from tyrantera.harness.domain.context import AssembledContext, SourceStatus, assemble
from tyrantera.harness.domain.cost import Pace, cheapest, fastest
from tyrantera.harness.domain.prompt import Section, SectionKey, ValueState, render, value_problems
from tyrantera.harness.domain.validation import Issue, Severity
from tyrantera.harness.runtime.provider import Message

# The others run without a key when their server does not ask for one.
KEY_NEEDED = frozenset(
    {Provider.anthropic, Provider.openai, Provider.google_gemini, Provider.azure}
)
MAX_PROMPT_CHARACTERS = 1_000_000


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    text: Text


@dataclass(frozen=True)
class Prepared:
    messages: list[Message]
    estimated_tokens: int
    context: AssembledContext
    # What came with the request, after the policies found by code. This is what a model judges.
    request: JsonObject
    added: JsonValue


def candidates(
    config: HarnessConfig,
    values: Mapping[str, JsonValue],
    estimated_tokens: int,
    *,
    only: str | None = None,
    paces: Mapping[str, Pace] | None = None,
) -> tuple[list[ModelBinding], str]:
    """The models to try, in order, and why the first one was chosen.

    There are none when a classifier has to choose. That is a model call, so the engine makes it,
    after the policies. `only` is the id of the one model a person picked. It takes the place of
    routing and fallback. `paces` are the times measured so far, for the fastest strategy.
    """
    models = config.models
    if only is not None:
        picked = [b for b in models.bindings if b.id == only]
        return picked, "picked by the person who started the run, without routing or fallback"
    if models.strategy == "cheapest":
        return cheapest(config, estimated_tokens)
    if models.strategy == "fastest":
        return fastest(config, estimated_tokens, paces or {})
    if models.strategy == "classified":
        return [], ""
    chosen, reason = models.bindings[0], "the first model"
    if models.strategy == "rules":
        declared = {v.name: v for v in config.instructions.variables}
        by_id = {b.id: b for b in models.bindings}
        reason = "no rule matched, so the first model"
        for index, rule in enumerate(models.rules):
            if matches(rule, effective_value(rule.variable, declared, values)):
                chosen, reason = by_id[rule.use], f"rule {index + 1}, on “{rule.variable}”"
                break
    if models.strategy == "ordered_fallback" or config.output.on_invalid == "fallback_model":
        return [chosen, *(b for b in models.bindings if b is not chosen)], reason
    return [chosen], reason


def reachable(
    config: HarnessConfig, *, scoring: str | None = None, only: str | None = None
) -> list[tuple[int, ModelBinding]]:
    """The models a run could call, with where each one is in the list.

    `scoring` is the id of a model that judges the answers of an evaluation, which no run calls.
    `only` is the id of the one model a run was told to use.
    """
    models = config.models
    routed = {b.id for b in models.bindings}
    if only is not None:
        routed = {only}
    elif models.strategy == "classified":
        routed = {c.use for c in models.categories} | {models.classifier or ""}
    elif models.strategy == "fixed" and config.output.on_invalid != "fallback_model":
        routed = {b.id for b in models.bindings[:1]}
    judges = any(p.enabled and p.kind in JUDGED_KINDS for p in config.guardrails.policies)
    return [
        (index, binding)
        for index, binding in enumerate(models.bindings)
        if binding.id in routed
        or binding.id == scoring
        or (judges and binding.id == config.guardrails.judge)
    ]


def run_blockers(
    config: HarnessConfig, *, scoring: str | None = None, only: str | None = None
) -> list[Issue]:
    """What this harness asks for that cannot be done yet.

    A run is refused instead of quietly leaving these out: a guardrail that is not enforced or a
    tool that is never offered would make the result misleading.
    """
    return list(_blockers(config, scoring, only))


def _blockers(config: HarnessConfig, scoring: str | None, only: str | None) -> Iterator[Issue]:
    def blocker(module: Module, path: str, code: str, message: str) -> Issue:
        return Issue(module=module, path=path, severity=Severity.error, code=code, message=message)

    for index, binding in reachable(config, scoring=scoring, only=only):
        path = f"models.bindings[{index}]"
        if binding.provider in OWN_ADDRESS and not binding.base_url:
            yield blocker(
                Module.models,
                f"{path}.base_url",
                "address_missing",
                f"“{binding.id}” has no address to call. Add it under Models and routing.",
            )
        if binding.provider in KEY_NEEDED and binding.credential is None:
            yield blocker(
                Module.models,
                f"{path}.credential",
                "credential_missing",
                f"“{binding.id}” needs an API key. Choose one under Models and routing.",
            )
    for index, tool in enumerate(config.tools.items):
        if not tool.enabled:
            continue
        path = f"tools.items[{index}]"
        if tool.handler is None:
            yield blocker(
                Module.tools,
                f"{path}.handler",
                "tool_without_address",
                f"“{tool.name}” has no address to call. Add one or turn it off.",
            )
        for name in ("input_schema", "output_schema"):
            if _has_pattern(getattr(tool, name)):
                yield blocker(
                    Module.tools,
                    f"{path}.{name}",
                    "pattern_not_checked",
                    f"“{tool.name}” cannot be checked against “pattern” yet. Remove it.",
                )
    if config.output.format == "json" and _has_pattern(config.output.json_schema):
        # Python's regular expressions cannot be interrupted, so a bad one would stall the server.
        yield blocker(
            Module.output,
            "output.json_schema",
            "pattern_not_checked",
            "Responses cannot be checked against “pattern” yet. Remove it from the schema.",
        )


def _has_pattern(node: Any) -> bool:
    if isinstance(node, dict):
        if isinstance(node.get("pattern"), str) or "patternProperties" in node:
            return True
        return any(_has_pattern(child) for child in node.values())
    return isinstance(node, list) and any(_has_pattern(child) for child in node)


def prepare(
    config: HarnessConfig, values: Mapping[str, JsonValue], history: Sequence[Turn]
) -> Prepared:
    """Render the messages to send. Raises `Invalid` when the request cannot be run as given."""
    # The transcript only ever comes from `history`, so it is always the text that was kept.
    given = {k: v for k, v in values.items() if k != "conversation_history"}
    problems = value_problems(config, given)
    if problems:
        raise Invalid("Some values cannot be used.", code="values_invalid", details=problems)

    message = given.get("user_message")
    contents = {
        ContextSourceKind.conversation_history: [t.text for t in history],
        ContextSourceKind.user_input: [message] if isinstance(message, str) else [],
    }
    fixed = render(config, {k: v for k, v in given.items() if k != "user_message"})
    context = assemble(config, contents, fixed=fixed)
    kept = {s.kind: s for s in context.sources}
    user = kept[ContextSourceKind.user_input]
    if context.refused or user.status == SourceStatus.dropped:
        raise Invalid(
            f"This does not fit. There is room for about {context.available_tokens:,} tokens of "
            "conversation and user message.",
            code="context_too_large",
        )
    if user.kept:
        given["user_message"] = user.kept[0]
    source = kept.get(ContextSourceKind.conversation_history)
    turns = [
        Message(role=turn.role, text=text)
        for turn, text in zip(history, source.kept if source else [], strict=False)
        if text
    ]
    given["conversation_history"] = "\n\n".join(f"{t.role.title()}: {t.text}" for t in turns)

    sections = render(config, given)
    if sum(s.characters for s in sections) > MAX_PROMPT_CHARACTERS:
        raise Invalid("The rendered prompt is too long.", code="context_too_large")
    budget = estimate(config, sections)
    texts = {s.key: _final_text(config, s) for s in sections}
    task = texts.pop(SectionKey.task, "")
    if not task.strip():
        raise Invalid("Write a user message.", code="message_missing")
    # A template that places the transcript itself should not also get it as messages.
    placed = any(g.variable == "conversation_history" for s in sections for g in s.segments)
    earlier = [] if placed else turns
    estimated = budget.estimated_tokens + estimate_turns(context, placed=placed)
    if estimated > budget.input_limit:
        raise Invalid(
            f"The prompt is about {estimated:,} tokens, over the {budget.input_limit:,} allowed.",
            code="context_too_large",
        )
    # A sensitive value never goes to a model, and a judge is one.
    apart = {"user_message", "conversation_history", "retrieved_context"}
    apart |= {v.name for v in config.instructions.variables if v.sensitive}
    others = {k: v for k, v in given.items() if k not in apart}
    request: JsonObject = {"user_message": given.get("user_message", "")}
    if others:
        request["values"] = others
    if turns:
        request["earlier_turns"] = [{"role": t.role, "text": t.text} for t in turns]
    return Prepared(
        messages=[
            Message("system", "\n\n".join(t for t in texts.values() if t.strip())),
            *earlier,
            Message("user", task),
        ],
        estimated_tokens=estimated,
        context=context,
        request=request,
        added=given.get("retrieved_context"),
    )


def estimate_turns(context: AssembledContext, *, placed: bool) -> int:
    """Tokens of the conversation, unless a template already holds it."""
    if placed:
        return 0
    return sum(
        s.kept_tokens for s in context.sources if s.kind == ContextSourceKind.conversation_history
    )


def _final_text(config: HarnessConfig, section: Section) -> str:
    optional = {v.name for v in config.instructions.variables if not v.required}
    parts = []
    for segment in section.segments:
        if segment.state in (ValueState.missing, ValueState.undeclared):
            if segment.variable not in optional:
                # Otherwise the model would be sent the placeholder itself.
                raise Invalid(
                    f"“{segment.variable}” has no value.",
                    code="values_invalid",
                    details={segment.variable: "The prompt uses this, so it needs a value."},
                )
            continue
        parts.append(segment.text)
    return "".join(parts)
