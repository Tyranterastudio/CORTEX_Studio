"""Turns the recorded steps of a run into nested spans with a start and an end."""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from tyrantera.harness.runtime.engine import (
    CategoryEvent,
    FailureEvent,
    RunState,
    StageEvent,
    Step,
)
from tyrantera.harness.runtime.guardrails import PolicyEvent
from tyrantera.harness.runtime.toolbox import ToolEvent

SpanKind = Literal[
    "run",
    "context",
    "classify",
    "routing",
    "model",
    "tool",
    "judge",
    "approval",
    "call",
    "check",
    "policy",
]

_KIND: dict[RunState, SpanKind] = {
    RunState.assembling_context: "context",
    RunState.classifying: "classify",
    RunState.routing: "routing",
    RunState.running: "model",
    RunState.validating_output: "check",
}


class Span(BaseModel):
    id: int
    parent: int | None = Field(description="Null only for the run itself, which comes first.")
    kind: SpanKind
    name: str | None = Field(default=None, description="The tool, policy or category it is about.")
    start_ms: int
    end_ms: int
    failed: bool = False
    detail: str


class _Tree:
    def __init__(self, duration_ms: int) -> None:
        root = Span(id=0, parent=None, kind="run", start_ms=0, end_ms=duration_ms, detail="")
        self.spans = [root]
        self.stage: Span | None = None
        self.tool: Span | None = None

    def add(self, kind: SpanKind, start: int, end: int, detail: str, parent: Span | None) -> Span:
        parent_id = parent.id if parent else 0
        span = Span(
            id=len(self.spans),
            parent=parent_id,
            kind=kind,
            start_ms=start,
            end_ms=end,
            detail=detail,
        )
        self.spans.append(span)
        return span

    def sorting(self) -> bool:
        return self.stage is not None and self.stage.kind == "classify"

    def close(self, at: int, *, tool: bool) -> None:
        if self.stage:
            self.stage.end_ms = at
            self.stage = None
        if tool and self.tool:
            self.tool.end_ms = at
            self.tool = None


def spans(steps: Sequence[Step], duration_ms: int) -> list[Span]:
    tree = _Tree(duration_ms)
    for step in steps:
        match step:
            case StageEvent():
                _stage(tree, step, duration_ms)
            case FailureEvent(then="default") if not tree.sorting():
                # It failed before the classifier was called.
                tree.close(step.at_ms, tool=True)
                tree.add("classify", step.at_ms, step.at_ms, step.detail, None).failed = True
            case FailureEvent(kind="circuit_open"):
                # The model was never called, so there is no stage that this ends.
                tree.close(step.at_ms, tool=True)
                tree.add("model", step.at_ms, step.at_ms, step.detail, None).failed = True
            case FailureEvent():
                if tree.stage:
                    # What follows is the wait before another attempt, not this one.
                    tree.stage.failed = True
                    tree.stage.detail = step.detail
                    tree.close(step.at_ms, tool=False)
            case PolicyEvent():
                span = tree.add(
                    "policy", step.at_ms, step.at_ms, step.detail, tree.stage or tree.tool
                )
                span.name = step.policy
                span.failed = step.decision in ("blocked", "declined")
            case CategoryEvent():
                # After a failure, the attempt that failed has ended already.
                at = step.at_ms
                span = tree.stage or tree.add("classify", at, at, step.detail, None)
                span.name, span.detail = step.category, step.detail
            case ToolEvent():
                _tool(tree, step)
    return tree.spans


def _stage(tree: _Tree, step: StageEvent, duration_ms: int) -> None:
    at = step.at_ms
    if step.state == RunState.tool_pending:
        # Coming back from an approval continues the same tool.
        tree.close(at, tool=False)
        if tree.tool is None:
            tree.tool = tree.add("tool", at, duration_ms, step.detail, None)
    elif step.state in (RunState.waiting_for_approval, RunState.judging):
        # Both can happen inside a tool call, which goes on after them.
        tree.close(at, tool=False)
        kind: SpanKind = "judge" if step.state == RunState.judging else "approval"
        tree.stage = tree.add(kind, at, duration_ms, step.detail, tree.tool)
    elif stage := _KIND.get(step.state):
        tree.close(at, tool=True)
        tree.stage = tree.add(stage, at, duration_ms, step.detail, None)
    else:
        tree.close(at, tool=True)
        tree.spans[0].detail = step.detail
        tree.spans[0].failed = step.state != RunState.completed


def _tool(tree: _Tree, step: ToolEvent) -> None:
    at = step.at_ms
    tree.close(at, tool=False)
    # One refused before it began has no stage of its own.
    tool = tree.tool or tree.add("tool", at, at, step.detail, None)
    tool.name, tool.detail, tool.failed = step.tool, step.detail, step.status != "done"
    if step.attempts:
        call = tree.add("call", max(tool.start_ms, at - step.duration_ms), at, step.detail, tool)
        call.failed = tool.failed
    tool.end_ms = at
    tree.tool = None
