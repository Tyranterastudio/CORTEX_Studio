"""Runs one prepared harness: calls models, retries, falls back, and checks the response.

The engine knows nothing about HTTP or the database. It reports through `emit` and returns an
`Outcome`; cancelling the task it runs in stops the model call.
"""

import asyncio
import random
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from tyrantera.harness.domain.budget import characters_per_token, output_tokens
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding
from tyrantera.harness.domain.config import Provider as ProviderName
from tyrantera.harness.runtime.guardrails import PolicyEvent, review, withholds_output
from tyrantera.harness.runtime.output import check
from tyrantera.harness.runtime.prepare import Prepared
from tyrantera.harness.runtime.provider import (
    Delta,
    FailureKind,
    Finished,
    Message,
    ModelRequest,
    Provider,
    ProviderError,
)


class RunState(StrEnum):
    assembling_context = "assembling_context"
    routing = "routing"
    running = "running"
    validating_output = "validating_output"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    timed_out = "timed_out"


_STOPPED = {RunState.failed, RunState.cancelled, RunState.timed_out}
_NEXT: dict[RunState | None, set[RunState]] = {
    None: {RunState.assembling_context, *_STOPPED},
    RunState.assembling_context: {RunState.routing, *_STOPPED},
    RunState.routing: {RunState.running, *_STOPPED},
    RunState.running: {RunState.running, RunState.validating_output, RunState.completed, *_STOPPED},
    RunState.validating_output: {RunState.running, RunState.completed, *_STOPPED},
}


class StageEvent(BaseModel):
    """The run moved on. These are stored, so they never hold prompt or response text."""

    type: Literal["stage"] = "stage"
    at_ms: int
    state: RunState
    detail: str


class FailureEvent(BaseModel):
    """A call or a response was not usable. Stored even when a later attempt succeeds."""

    type: Literal["failure"] = "failure"
    at_ms: int
    kind: str
    model: str
    detail: str
    then: Literal["retry", "repair", "fallback", "stop"]


class DeltaEvent(BaseModel):
    """Provisional text. Only the result holds an accepted response."""

    type: Literal["delta"] = "delta"
    text: str
    thinking: bool


class ResetEvent(BaseModel):
    """Discard the provisional text: another attempt is starting."""

    type: Literal["reset"] = "reset"


Step = StageEvent | FailureEvent | PolicyEvent
Emit = Callable[[Step | DeltaEvent | ResetEvent], None]


@dataclass
class Outcome:
    state: RunState = RunState.assembling_context
    output: str | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    first_token_ms: int | None = None
    duration_ms: int = 0
    model_calls: int = 0
    cut_off: bool = False
    error_code: str | None = None
    error_message: str | None = None
    steps: list[Step] = field(default_factory=list)


class _Stop(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message


class Engine:
    def __init__(
        self, config: HarnessConfig, providers: Mapping[ProviderName, Provider], emit: Emit
    ) -> None:
        self._config = config
        self._providers = providers
        self._emit = emit
        self._withhold = withholds_output(config)
        self._started = time.monotonic()
        self._state: RunState | None = None
        self.outcome = Outcome()

    async def run(
        self,
        prepared: Prepared,
        candidates: Sequence[ModelBinding],
        reason: str,
        decisions: Sequence[PolicyEvent] = (),
    ) -> Outcome:
        """`decisions` are those already made about the request, which `prepared` reflects."""
        limits = self._config.limits
        out = self.outcome
        try:
            async with asyncio.timeout(limits.max_wall_clock_seconds):
                self._decided(decisions)
                self._enter(RunState.assembling_context, _context_summary(prepared))
                self._enter(RunState.routing, f"{candidates[0].model}: {reason}.")
                out.output = await self._answer(prepared, candidates)
            done = "Accepted."
            if out.cut_off:
                done = "Accepted, but the model reached the output limit and was cut off."
            self._enter(RunState.completed, done)
        except _Stop as stop:
            self._end(RunState.failed, stop.code, stop.message)
        except TimeoutError:
            self._end(
                RunState.timed_out,
                "run_timeout",
                f"The run passed its limit of {limits.max_wall_clock_seconds:g} seconds. "
                "You can raise the run time under Execution limits.",
            )
        except asyncio.CancelledError:
            self._end(RunState.cancelled, "cancelled", "Stopped.")
        out.duration_ms = self._now()
        return out

    def _now(self) -> int:
        return round((time.monotonic() - self._started) * 1000)

    def _step(self, step: Step) -> None:
        self.outcome.steps.append(step)
        self._emit(step)

    def _enter(self, state: RunState, detail: str) -> None:
        if state not in _NEXT.get(self._state, set()):
            raise RuntimeError(f"a run cannot go from {self._state} to {state}")
        self._state = self.outcome.state = state
        self._step(StageEvent(at_ms=self._now(), state=state, detail=detail))

    def _end(self, state: RunState, code: str, message: str) -> None:
        self.outcome.error_code = code
        self.outcome.error_message = message
        self._enter(state, message)

    def _decided(self, decisions: Sequence[PolicyEvent]) -> None:
        for decision in decisions:
            self._step(decision.model_copy(update={"at_ms": self._now()}))
            if decision.decision == "blocked":
                raise _Stop("policy_blocked", f"Blocked by “{decision.policy}”. {decision.detail}")

    def _failed(
        self,
        binding: ModelBinding,
        kind: str,
        detail: str,
        then: Literal["retry", "repair", "fallback", "stop"],
    ) -> None:
        self._step(
            FailureEvent(
                at_ms=self._now(), kind=kind, model=binding.model, detail=detail, then=then
            )
        )
        if then != "stop":
            self._emit(ResetEvent())

    async def _answer(self, prepared: Prepared, candidates: Sequence[ModelBinding]) -> str:
        """An accepted response from the first candidate that gives one."""
        for index, binding in enumerate(candidates):
            last = index == len(candidates) - 1
            falls_back = not last and self._config.models.strategy == "ordered_fallback"
            try:
                accepted = await self._ask(binding, prepared, last=last)
            except ProviderError as error:
                self._failed(
                    binding, error.kind, error.message, "fallback" if falls_back else "stop"
                )
                if not falls_back:
                    raise _Stop(error.kind, error.message) from None
                continue
            if accepted is not None:
                return await self._reviewed(accepted)
        raise RuntimeError("the last candidate neither answered nor stopped the run")

    async def _reviewed(self, text: str) -> str:
        """The response after the output policies. Raises `_Stop` when one blocks it."""
        kept, decisions = await asyncio.to_thread(review, self._config, text)
        self._decided(decisions)
        out = self._config.output
        if kept != text and out.format == "json" and out.json_schema is not None:
            problems = await asyncio.to_thread(check, kept, out.json_schema)
            if problems:
                raise _Stop(
                    "policy_blocked",
                    "Redacting the response left it not matching its schema, so it was refused. "
                    + " ".join(problems),
                )
        return kept

    async def _ask(self, binding: ModelBinding, prepared: Prepared, *, last: bool) -> str | None:
        """The accepted response, or None when it is invalid and the next model should try."""
        out = self._config.output
        schema = out.json_schema if out.format == "json" else None
        messages, estimated = prepared.messages, prepared.estimated_tokens
        repairs = out.max_repair_attempts if out.on_invalid == "retry_with_feedback" else 0
        while True:
            text = await self._call(binding, messages, estimated)
            if schema is None:
                return text
            self._enter(RunState.validating_output, "Checking the response against the schema.")
            problems = await asyncio.to_thread(check, text, schema)
            if not problems:
                return text
            detail = " ".join(problems)
            if repairs > 0:
                repairs -= 1
                self._failed(binding, "output_invalid", detail, "repair")
                feedback = (
                    "Your last response was refused:\n"
                    + "\n".join(problems)
                    + "\nAnswer again with only JSON that matches the schema."
                )
                messages = [
                    *prepared.messages,
                    Message("assistant", text),
                    Message("user", feedback),
                ]
                added = (len(text) + len(feedback)) / characters_per_token(self._config)
                estimated = prepared.estimated_tokens + round(added)
            elif out.on_invalid == "fallback_model" and not last:
                self._failed(binding, "output_invalid", detail, "fallback")
                return None
            else:
                self._failed(binding, "output_invalid", detail, "stop")
                raise _Stop("output_invalid", f"The response was refused. {detail}")

    async def _call(self, binding: ModelBinding, messages: list[Message], estimated: int) -> str:
        """One response, retrying the kinds of failure the harness allows."""
        rel = self._config.reliability
        request = ModelRequest(
            binding=binding,
            messages=messages,
            max_output_tokens=output_tokens(self._config, binding),
            estimated_input_tokens=estimated,
            output_schema=(
                self._config.output.json_schema if self._config.output.format == "json" else None
            ),
        )
        attempt = 1
        while True:
            if self.outcome.model_calls >= self._config.limits.max_steps:
                raise _Stop(
                    "step_limit",
                    f"The run reached its limit of {self._config.limits.max_steps} model calls.",
                )
            self.outcome.model_calls += 1
            again = f", attempt {attempt} of {rel.max_attempts}" if attempt > 1 else ""
            held = " Its text is held back until the policies pass." if self._withhold else ""
            self._enter(RunState.running, f"Asking {binding.model}{again}.{held}")
            try:
                return await self._attempt(request)
            except ProviderError as error:
                if attempt >= rel.max_attempts or not error.retryable(rel.retry_on):
                    raise
                self._failed(binding, error.kind, error.message, "retry")
            wait = min(rel.max_backoff_ms, rel.initial_backoff_ms * 2 ** (attempt - 1)) / 1000
            if rel.jitter:
                wait *= random.uniform(0.5, 1)  # noqa: S311
            await asyncio.sleep(wait)
            attempt += 1

    async def _attempt(self, request: ModelRequest) -> str:
        out = self.outcome
        out.provider, out.model = request.binding.provider, request.binding.model
        parts: list[str] = []
        limit = self._config.reliability.attempt_timeout_seconds
        try:
            async with (
                asyncio.timeout(limit),
                aclosing(self._providers[request.binding.provider].stream(request)) as stream,
            ):
                async for part in stream:
                    if isinstance(part, Delta):
                        if out.first_token_ms is None:
                            out.first_token_ms = self._now()
                        if not part.thinking:
                            parts.append(part.text)
                        if not self._withhold:
                            self._emit(DeltaEvent(text=part.text, thinking=part.thinking))
                    elif isinstance(part, Finished):
                        out.input_tokens = _add(out.input_tokens, part.input_tokens)
                        out.output_tokens = _add(out.output_tokens, part.output_tokens)
                        out.cut_off = part.cut_off
        except TimeoutError:
            raise ProviderError(
                FailureKind.provider_timeout,
                f"{request.binding.model} did not finish within {limit:g} seconds. A large model "
                "can need longer, above all on its first answer. You can raise the attempt "
                "timeout under Reliability.",
            ) from None
        return "".join(parts)


def _add(total: int | None, more: int | None) -> int | None:
    return total if more is None else (total or 0) + more


def _context_summary(prepared: Prepared) -> str:
    cut = [s.kind.replace("_", " ") for s in prepared.context.sources if s.status == "trimmed"]
    dropped = [s.kind.replace("_", " ") for s in prepared.context.sources if s.status == "dropped"]
    text = f"About {prepared.estimated_tokens:,} tokens."
    if cut:
        text += f" Cut to fit: {', '.join(cut)}."
    if dropped:
        text += f" Dropped: {', '.join(dropped)}."
    return text
