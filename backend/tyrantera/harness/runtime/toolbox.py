"""Decides whether a tool call may happen, makes it, and checks what comes back.

The model only ever asks. Every decision here is made by this code from the saved configuration.
"""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, JsonValue

from tyrantera.harness.domain.config import HarnessConfig, JsonObject, Tool
from tyrantera.harness.runtime.guardrails import PolicyEvent, screen_tool
from tyrantera.harness.runtime.http_tool import HttpTools, Sign, ToolError
from tyrantera.harness.runtime.output import check_value, parse
from tyrantera.harness.runtime.provider import ToolCall, ToolSpec, readable


class ToolEvent(BaseModel):
    """How a call ended. Stored, so it names the tool and never quotes what was sent or returned."""

    type: Literal["tool"] = "tool"
    at_ms: int = 0
    tool: str | None
    status: Literal["done", "failed", "refused", "declined"]
    approved: bool | None = None
    attempts: int = 0
    duration_ms: int = 0
    detail: str


class ToolCallEvent(BaseModel):
    """Shown to whoever runs the harness and not stored."""

    type: Literal["tool_call"] = "tool_call"
    call_id: uuid.UUID
    tool: str
    arguments: JsonObject
    needs_approval: bool


class ToolResultEvent(BaseModel):
    """What the model is told. Shown and not stored."""

    type: Literal["tool_result"] = "tool_result"
    call_id: uuid.UUID
    text: str


Approve = Callable[[uuid.UUID], Awaitable[bool]]

# Given the name of a stored API key, returns what adds it to a call.
Keys = Callable[[str], Sign]


async def nothing() -> None:
    """For work that is never done again, so that nobody has to know what it changed."""


@dataclass
class Answer:
    text: str
    event: ToolEvent
    decisions: list[PolicyEvent] = field(default_factory=list)


@dataclass(frozen=True)
class Checked:
    tool: Tool
    arguments: JsonObject
    decisions: list[PolicyEvent]


class Toolbox:
    def __init__(
        self,
        config: HarnessConfig,
        http: HttpTools,
        keys: Keys,
        acting: Callable[[], Awaitable[None]] = nothing,
    ) -> None:
        """`acting` is awaited before each call that can change something. If it raises, there is
        no call."""
        self._acting = acting
        self._keys = keys
        self._config = config
        self._http = http
        self._tools = {t.name: t for t in config.tools.items if t.enabled and t.handler}

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(ToolSpec(t.name, t.description, t.input_schema) for t in self._tools.values())

    async def check(self, call: ToolCall) -> Checked | Answer:
        """The call as it may be made, or why it may not."""
        tool = self._tools.get(call.name)
        if tool is None:
            names = ", ".join(self._tools)
            return Answer(
                f"There is no tool with that name. The tools are: {names}.",
                ToolEvent(
                    tool=None,
                    status="refused",
                    detail="The model asked for a tool this harness does not have.",
                ),
            )
        problems = await self._problems(call.arguments, tool)
        if problems:
            return _refused(tool, problems)
        arguments, decisions = await asyncio.to_thread(screen_tool, self._config, call.arguments)
        blocked = bool(decisions) and decisions[-1].decision == "blocked"
        if arguments != call.arguments and not blocked:
            problems = await self._problems(arguments, tool)
            if problems:
                return _refused(tool, problems, decisions)
        assert isinstance(arguments, dict)  # noqa: S101
        return Checked(tool, arguments, decisions)

    async def _problems(self, arguments: JsonValue, tool: Tool) -> list[str]:
        if not isinstance(arguments, dict):
            return ["$: the input has to be an object."]
        return await asyncio.to_thread(check_value, arguments, tool.input_schema)

    async def use(self, checked: Checked, call_id: uuid.UUID, *, approved: bool | None) -> Answer:
        tool = checked.tool
        if tool.effect != "read":
            await self._acting()
        started = time.monotonic()
        attempt = 0
        while True:
            attempt += 1
            try:
                async with asyncio.timeout(tool.timeout_seconds):
                    text = await self._call(tool, checked.arguments, call_id)
                break
            except TimeoutError:
                error = ToolError(
                    f"The tool did not answer within {tool.timeout_seconds:g} seconds.",
                    retryable=True,
                )
            except ToolError as raised:
                error = raised
            if not error.retryable or attempt >= tool.max_attempts:
                return Answer(
                    f"The tool failed. {error.message}",
                    _event(tool, "failed", error.message, started, attempt, approved),
                )
            await asyncio.sleep(min(2.0, 0.25 * 2**attempt))

        value: JsonValue = text
        parsed = parse(text)
        if parsed is not None:
            value = parsed.value
        if tool.output_schema is not None:
            problems = (
                ["The answer is not valid JSON."]
                if parsed is None
                else await asyncio.to_thread(check_value, value, tool.output_schema)
            )
            if problems:
                detail = "The tool's answer does not match its schema. " + " ".join(problems)
                return Answer(detail, _event(tool, "failed", detail, started, attempt, approved))
        kept, decisions = await asyncio.to_thread(screen_tool, self._config, value)
        if kept != value:
            text = kept if isinstance(kept, str) else json.dumps(kept, ensure_ascii=False)
            text = readable(text)
        size = f"Answered with {len(text):,} characters."
        return Answer(text, _event(tool, "done", size, started, attempt, approved), decisions)

    async def _call(self, tool: Tool, arguments: JsonObject, call_id: uuid.UUID) -> str:
        if tool.handler is None:
            raise ToolError("This tool has no address to call.")
        name = tool.handler.credential
        sign = self._keys(name) if name else None
        return await self._http.call(tool.handler, arguments, call_id=str(call_id), sign=sign)


def declined(tool: Tool) -> Answer:
    return Answer(
        "No one approved this call. Do not ask for it again.",
        ToolEvent(
            tool=tool.name, status="declined", approved=False, detail="No one approved the call."
        ),
    )


def _refused(tool: Tool, problems: list[str], decisions: list[PolicyEvent] | None = None) -> Answer:
    detail = " ".join(problems)
    return Answer(
        f"The input was refused. {detail}",
        ToolEvent(tool=tool.name, status="refused", detail=f"The input was refused. {detail}"),
        decisions or [],
    )


def _event(
    tool: Tool,
    status: Literal["done", "failed"],
    detail: str,
    started: float,
    attempts: int,
    approved: bool | None,
) -> ToolEvent:
    return ToolEvent(
        tool=tool.name,
        status=status,
        approved=approved,
        attempts=attempts,
        duration_ms=round((time.monotonic() - started) * 1000),
        detail=detail,
    )
