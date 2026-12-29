"""The execution path a configuration describes, derived from the configuration itself."""

from enum import StrEnum

from pydantic import BaseModel

from tyrantera.harness.domain.config import GuardrailStage, HarnessConfig, Module


class StageMode(StrEnum):
    always = "always"
    conditional = "conditional"
    off = "off"


class Stage(BaseModel):
    id: str
    label: str
    module: Module | None
    mode: StageMode
    summary: str


def _count(n: int, noun: str, plural: str | None = None) -> str:
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def describe(config: HarnessConfig) -> list[Stage]:
    def guard(stage: GuardrailStage) -> int:
        return sum(p.enabled and p.stage == stage for p in config.guardrails.policies)

    def policy_stage(id_: str, label: str, count: int) -> Stage:
        return Stage(
            id=id_,
            label=label,
            module=Module.guardrails,
            mode=StageMode.always if count else StageMode.off,
            summary=_count(count, "policy", "policies") if count else "No policies",
        )

    required = sum(v.required for v in config.instructions.variables)
    sources = sum(s.enabled for s in config.context.sources)
    bindings = config.models.bindings
    tools = [t for t in config.tools.items if t.enabled]
    approvals = sum(t.approval == "always" for t in tools)
    out = config.output

    route = {
        "fixed": "Fixed model",
        "ordered_fallback": "Ordered fallback",
        "rules": _count(len(config.models.rules), "rule"),
        "cheapest": "Cheapest that fits",
        "fastest": "Fastest that fits",
        "classified": _count(len(config.models.categories), "category", "categories"),
    }[config.models.strategy]
    answers = bindings[0].model if bindings else "No model"
    choice = bindings if config.models.by_fit else []
    if config.models.strategy == "classified":
        choice = config.models.sorted_to()
    if choice:
        answers = f"One of {len(choice)} models" if len(choice) > 1 else choice[0].model
    tool_summary = _count(len(tools), "tool") if tools else "No tools"
    if approvals:
        tool_summary += f", {approvals} with approval"

    return [
        Stage(
            id="input",
            label="Validate input",
            module=Module.instructions,
            mode=StageMode.always,
            summary=_count(required, "required variable") if required else "User message only",
        ),
        policy_stage("input_policies", "Input policies", guard(GuardrailStage.input)),
        Stage(
            id="context",
            label="Assemble context",
            module=Module.context,
            mode=StageMode.always,
            summary=_count(sources, "source"),
        ),
        policy_stage("context_policies", "Context policies", guard(GuardrailStage.context)),
        Stage(
            id="routing",
            label="Route",
            module=Module.models,
            mode=StageMode.always if bindings else StageMode.off,
            summary=route if bindings else "No model",
        ),
        Stage(
            id="model",
            label="Run model",
            module=Module.models,
            mode=StageMode.always if bindings else StageMode.off,
            summary=answers,
        ),
        Stage(
            id="tools",
            label="Run tools",
            module=Module.tools,
            mode=StageMode.conditional if tools else StageMode.off,
            summary=tool_summary,
        ),
        Stage(
            id="output",
            label="Validate output",
            module=Module.output,
            mode=StageMode.always if out.format == "json" else StageMode.off,
            summary="JSON schema" if out.format == "json" else "Free text",
        ),
        policy_stage("output_policies", "Output policies", guard(GuardrailStage.output)),
        Stage(
            id="trace",
            label="Record trace",
            module=Module.observability,
            mode=StageMode.always,
            summary=f"Kept {_count(config.observability.retention_days, 'day')}",
        ),
    ]
