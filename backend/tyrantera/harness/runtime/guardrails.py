"""Enforces a harness's policies in server code, where a prompt cannot talk its way past them."""

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from tyrantera.harness.domain.config import (
    JUDGED_KINDS,
    Guardrail,
    GuardrailStage,
    HarnessConfig,
)
from tyrantera.harness.runtime.detect import Detector, citations, detectors, find, redact
from tyrantera.harness.runtime.prepare import Turn
from tyrantera.harness.runtime.provider import readable

Decision = Literal[
    "passed",
    "blocked",
    "redacted",
    "warned",
    "logged",
    "held",
    "escalated",
    "approved",
    "declined",
]

_WHERE = {
    GuardrailStage.input: "the request",
    GuardrailStage.context: "the added context",
    GuardrailStage.tool: "the tool call",
    GuardrailStage.output: "the response",
}
_DECISIONS: dict[str, Decision] = {
    "block": "blocked",
    "redact": "redacted",
    "warn": "warned",
    "log": "logged",
    "require_approval": "held",
    "escalate": "escalated",
}
_JUDGED = {
    "prompt_injection": "attempt to steer the model",
    "domain_restriction": "off-topic subject",
    "unsupported_claims": "unsupported claim",
}


class PolicyEvent(BaseModel):
    """What one policy decided. Stored, so it counts what was found and never quotes it."""

    type: Literal["policy"] = "policy"
    at_ms: int = 0
    policy: str
    kind: str
    stage: GuardrailStage
    severity: str
    decision: Decision
    judged_by: str | None = Field(
        default=None, description="The model whose judgement this is. Null when code decided."
    )
    detail: str


@dataclass
class Screened:
    values: dict[str, JsonValue]
    history: list[Turn]
    decisions: list[PolicyEvent] = field(default_factory=list)


def policies(
    config: HarnessConfig, stage: GuardrailStage, *, judged: bool = False
) -> list[Guardrail]:
    """The policies of a stage that code decides, or those that a model has to judge."""
    return [
        p
        for p in config.guardrails.policies
        if p.enabled and p.stage == stage and (p.kind in JUDGED_KINDS) == judged
    ]


def withholds_output(config: HarnessConfig) -> bool:
    """Whether text must not be shown as it arrives, because a policy may still remove it."""
    return any(
        p.enabled
        and p.stage == "output"
        and p.enforcement in ("block", "redact", "require_approval", "escalate")
        for p in config.guardrails.policies
    )


def screen(
    config: HarnessConfig, values: Mapping[str, JsonValue], history: Sequence[Turn]
) -> Screened:
    """Apply the input and context policies that code decides, up to the first that blocks."""
    out = Screened(dict(values), list(history))
    for policy in policies(config, GuardrailStage.input):
        check = _Check(policy)
        request = {k: v for k, v in out.values.items() if k != "retrieved_context"}
        out.values |= {k: check.apply(v) for k, v in request.items()}
        out.history = [Turn(role=t.role, text=check.text(t.text)) for t in out.history]
        out.decisions.append(check.decide())
        if out.decisions[-1].decision == "blocked":
            return out
    for policy in policies(config, GuardrailStage.context):
        check = _Check(policy)
        if "retrieved_context" in out.values:
            out.values["retrieved_context"] = check.apply(out.values["retrieved_context"])
        out.decisions.append(check.decide())
        if out.decisions[-1].decision == "blocked":
            return out
    return out


def screen_tool(config: HarnessConfig, value: JsonValue) -> tuple[JsonValue, list[PolicyEvent]]:
    """Apply the tool policies to a call's arguments, or to what the tool answered."""
    decisions: list[PolicyEvent] = []
    for policy in policies(config, GuardrailStage.tool):
        check = _Check(policy)
        value = check.apply(value)
        decisions.append(check.decide())
        if decisions[-1].decision == "blocked":
            break
    return value, decisions


def review(config: HarnessConfig, text: str) -> tuple[str, list[PolicyEvent]]:
    """Apply the output policies to a response that already passed its schema."""
    decisions: list[PolicyEvent] = []
    is_json = config.output.format == "json"
    for policy in policies(config, GuardrailStage.output):
        if policy.kind == "required_citations":
            decisions.append(_cited(policy, text))
        else:
            check = _Check(policy)
            if is_json:
                # Inside the parsed value, so an escape such as \u0040 hides nothing.
                value = check.apply(json.loads(text))
                if check.found and policy.enforcement == "redact":
                    text = readable(json.dumps(value, ensure_ascii=False))
            else:
                text = check.text(text)
            decisions.append(check.decide())
        if decisions[-1].decision == "blocked":
            break
    return text, decisions


class _Check:
    """One policy, applied to every piece of text it covers."""

    def __init__(self, policy: Guardrail) -> None:
        self._policy = policy
        self._detectors: list[Detector] = detectors(policy)
        self.found: Counter[str] = Counter()

    def text(self, text: str) -> str:
        found = find(text, self._detectors)
        self.found.update(f.label for f in found)
        return redact(text, found) if found and self._policy.enforcement == "redact" else text

    def apply(self, value: JsonValue) -> JsonValue:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(k): self.apply(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.apply(v) for v in value]
        if isinstance(value, int | float) and not isinstance(value, bool):
            text = str(value)
            kept = self.text(text)
            return value if kept == text else kept
        return value

    def decide(self) -> PolicyEvent:
        where = _WHERE[self._policy.stage]
        if not self.found:
            return _event(self._policy, "passed", f"Found nothing in {where}.")
        counts = ", ".join(
            f"{count} {label if count == 1 else _plural(label)}"
            for label, count in sorted(self.found.items())
        )
        decision = _DECISIONS[self._policy.enforcement]
        return _event(self._policy, decision, f"Found {counts} in {where}.")


def _plural(label: str) -> str:
    return f"{label}es" if label.endswith("s") else f"{label}s"


def _cited(policy: Guardrail, text: str) -> PolicyEvent:
    found, needed = citations(text), policy.settings.min_citations
    detail = f"Found {found} of the {needed} citations needed."
    return _event(policy, "passed" if found >= needed else _DECISIONS[policy.enforcement], detail)


def judged(policy: Guardrail, model: str, breaks: bool | None, problem: str = "") -> PolicyEvent:
    """What a model's judgement means. None is no usable judgement, which counts as found."""
    what, where = _JUDGED[policy.kind], _WHERE[policy.stage]
    if breaks is None:
        detail = f"{model} could not judge {where}, so this counts as found. {problem}"
    else:
        detail = f"{model} judged that there is {'an' if breaks else 'no'} {what} in {where}."
    decision = "passed" if breaks is False else _DECISIONS[policy.enforcement]
    return _event(policy, decision, detail).model_copy(update={"judged_by": model})


def _event(policy: Guardrail, decision: Decision, detail: str) -> PolicyEvent:
    return PolicyEvent(
        policy=policy.id,
        kind=policy.kind,
        stage=policy.stage,
        severity=policy.severity,
        decision=decision,
        detail=detail,
    )
