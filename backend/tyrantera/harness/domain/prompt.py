"""Turns a configuration and test values into the text a model would receive.

The Studio's preview and the Phase 3 runtime share this, so what an author sees is what is sent.
Sensitive values are replaced here, before anything leaves the domain layer.
"""

import json
from collections.abc import Iterator, Mapping
from enum import StrEnum

from pydantic import BaseModel, Field, JsonValue

from tyrantera.harness.domain.condition import effective_value, matches
from tyrantera.harness.domain.config import Behaviour, HarnessConfig, Variable
from tyrantera.harness.domain.template import BUILTIN_VARIABLES, split, split_fragments

REDACTED = "[redacted]"


class SectionKey(StrEnum):
    system = "system"
    behaviour = "behaviour"
    developer = "developer"
    conditional = "conditional"
    task = "task"


class ValueState(StrEnum):
    given = "given"
    default = "default"
    missing = "missing"
    redacted = "redacted"
    undeclared = "undeclared"


class Segment(BaseModel):
    text: str
    variable: str | None = None
    state: ValueState | None = None
    fragment: str | None = Field(default=None, description="The fragment this text came from.")


class Section(BaseModel):
    key: SectionKey
    segments: list[Segment]

    @property
    def characters(self) -> int:
        """The length of the text, without building it: a repeated value can make it enormous."""
        return sum(len(s.text) for s in self.segments)


_TONE = {
    "neutral": None,
    "warm": "Use a warm, friendly tone.",
    "direct": "Be direct. Lead with the answer.",
    "formal": "Use a formal, professional tone.",
    "playful": "Use a light, playful tone.",
}
_VERBOSITY = {
    "brief": "Keep answers short.",
    "balanced": None,
    "detailed": "Give thorough, detailed answers.",
}
_UNCERTAINTY = {
    "state_uncertainty": "When you are not sure, say so.",
    "ask_clarifying_question": "When you are not sure, ask a clarifying question.",
    "decline": "When you are not sure, say that you cannot answer.",
}
_REFUSAL = {
    "explain": "When you cannot help, explain why.",
    "brief": "When you cannot help, say so briefly.",
    "redirect": "When you cannot help, point to something you can help with.",
}
_CITATIONS = {
    "off": None,
    "when_available": "Cite your sources when you have them.",
    "required": "Cite a source for every factual claim.",
}


def behaviour_instructions(behaviour: Behaviour) -> str:
    """Behaviour settings only reach a model as instructions. They are not enforced."""
    lines = [
        _TONE[behaviour.tone],
        _VERBOSITY[behaviour.verbosity],
        _UNCERTAINTY[behaviour.uncertainty],
        _REFUSAL[behaviour.refusal],
        _CITATIONS[behaviour.citations],
    ]
    if behaviour.languages:
        lines.append(f"Answer only in these languages: {', '.join(behaviour.languages)}.")
    lines += [f"Stay within this constraint: {c}" for c in behaviour.domain_constraints]
    lines.append(behaviour.custom.strip())
    return "\n".join(line for line in lines if line)


def matches_type(value: JsonValue, type_: str) -> bool:
    match type_:
        case "string":
            return isinstance(value, str)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "boolean":
            return isinstance(value, bool)
        case "object":
            return isinstance(value, dict)
        case _:
            return isinstance(value, list)


def value_problems(config: HarnessConfig, values: Mapping[str, JsonValue]) -> dict[str, str]:
    """Why each value would be refused, keyed by variable. Never quotes the value."""
    declared = {v.name: v for v in config.instructions.variables}
    problems: dict[str, str] = {}
    for name, value in values.items():
        if name in BUILTIN_VARIABLES:
            if not isinstance(value, str):
                problems[name] = "This has to be text."
        elif name not in declared:
            problems[name] = "This variable is not declared."
        elif not matches_type(value, declared[name].type):
            problems[name] = f"This is not a {declared[name].type}."
    for name, variable in declared.items():
        if variable.required and name not in values:
            problems[name] = "A run without this value is refused."
    return problems


def _resolve(
    name: str, declared: Mapping[str, Variable], values: Mapping[str, JsonValue]
) -> tuple[JsonValue, ValueState]:
    variable = declared.get(name)
    if variable is None and name not in BUILTIN_VARIABLES:
        return None, ValueState.undeclared
    if variable is not None and variable.sensitive:
        return REDACTED, ValueState.redacted
    value = effective_value(name, declared, values)
    if name in values:
        return value, ValueState.given
    return value, ValueState.missing if value is None else ValueState.default


def conditions_met(config: HarnessConfig, values: Mapping[str, JsonValue]) -> list[bool]:
    """Whether each conditional instruction applies, in the order they are listed."""
    declared = {v.name: v for v in config.instructions.variables}
    return [
        matches(c.when, effective_value(c.when.variable, declared, values))
        for c in config.instructions.conditional
    ]


def render(
    config: HarnessConfig, values: Mapping[str, JsonValue], *, every_condition: bool = False
) -> list[Section]:
    """The sections that would be sent, in order. Empty sections are left out.

    `every_condition` treats all conditional instructions as applying, to measure the longest case.

    Segments share the text of repeated values, so this stays small. Check `Section.characters`
    before joining or serialising them.
    """
    ins = config.instructions
    declared = {v.name: v for v in ins.variables}
    fragments = {f.name: f.text for f in ins.fragments}
    resolved: dict[str, tuple[str, ValueState]] = {}

    def segments(template: str) -> Iterator[Segment]:
        for raw, name in split_fragments(template):
            if name in fragments:
                yield from filled(fragments[name], name)
            else:
                yield from filled(raw, None)

    def filled(template: str, fragment: str | None) -> Iterator[Segment]:
        for raw, name in split(template):
            if name is None:
                yield Segment(text=raw, fragment=fragment)
            else:
                if name not in resolved:
                    value, state = _resolve(name, declared, values)
                    unresolved = state in (ValueState.missing, ValueState.undeclared)
                    resolved[name] = (raw if unresolved else _as_text(value), state)
                text, state = resolved[name]
                yield Segment(text=text, variable=name, state=state, fragment=fragment)

    applied = [
        c.text
        for c, met in zip(ins.conditional, conditions_met(config, values), strict=True)
        if met or every_condition
    ]
    # Without a task template, the user message is sent as it is.
    templates = {
        SectionKey.system: ins.system,
        SectionKey.behaviour: None,
        SectionKey.developer: ins.developer,
        SectionKey.conditional: "\n\n".join(text for text in applied if text.strip()),
        SectionKey.task: ins.task if ins.task.strip() else "{{user_message}}",
    }
    sections = []
    for key, template in templates.items():
        if template is None:
            # Settings, not a template: braces in them are ordinary text.
            text = behaviour_instructions(config.behaviour)
            sections.append(Section(key=key, segments=[Segment(text=text)]))
        elif template.strip():
            sections.append(Section(key=key, segments=list(segments(template))))
    return sections


def _as_text(value: JsonValue) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
