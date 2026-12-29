"""Runs one prepared harness: calls models, retries, falls back, and checks the response.

The engine knows nothing about HTTP or the database. It reports through `emit` and returns an
`Outcome`; cancelling the task it runs in stops the model call.
"""

import asyncio
import json
import math
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager, aclosing, nullcontext
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from tyrantera.harness.domain.budget import (
    call_cost,
    characters_per_token,
    output_tokens,
    tokens_for,
)
from tyrantera.harness.domain.config import (
    JUDGED_KINDS,
    Guardrail,
    GuardrailStage,
    HarnessConfig,
    JsonObject,
    ModelBinding,
)
from tyrantera.harness.domain.config import Provider as ProviderName
from tyrantera.harness.domain.evaluation import Judgement
from tyrantera.harness.runtime import classify, judge
from tyrantera.harness.runtime.guardrails import (
    PolicyEvent,
    judged,
    policies,
    review,
    withholds_output,
)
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
    Replay,
    ToolCall,
    ToolSpec,
    sound,
)
from tyrantera.harness.runtime.toolbox import (
    Answer,
    Approve,
    Toolbox,
    ToolCallEvent,
    ToolEvent,
    ToolResultEvent,
    declined,
)


class RunState(StrEnum):
    # Only of a background run that nothing has begun to run.
    queued = "queued"
    judging = "judging"
    assembling_context = "assembling_context"
    classifying = "classifying"
    routing = "routing"
    running = "running"
    tool_pending = "tool_pending"
    waiting_for_approval = "waiting_for_approval"
    validating_output = "validating_output"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    timed_out = "timed_out"


_STOPPED = {RunState.failed, RunState.cancelled, RunState.timed_out}
_NEXT: dict[RunState | None, set[RunState]] = {
    None: {
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.assembling_context,
        *_STOPPED,
    },
    # A policy can be judged, or handed to a person, at every stage.
    RunState.judging: {
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.assembling_context,
        RunState.tool_pending,
        RunState.running,
        RunState.completed,
        *_STOPPED,
    },
    RunState.assembling_context: {RunState.classifying, RunState.routing, *_STOPPED},
    RunState.classifying: {RunState.classifying, RunState.routing, *_STOPPED},
    RunState.routing: {RunState.running, *_STOPPED},
    RunState.running: {
        RunState.running,
        RunState.tool_pending,
        RunState.validating_output,
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.completed,
        *_STOPPED,
    },
    RunState.tool_pending: {
        RunState.tool_pending,
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.running,
        *_STOPPED,
    },
    RunState.waiting_for_approval: {
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.assembling_context,
        RunState.tool_pending,
        RunState.running,
        RunState.completed,
        *_STOPPED,
    },
    RunState.validating_output: {
        RunState.running,
        RunState.judging,
        RunState.waiting_for_approval,
        RunState.completed,
        *_STOPPED,
    },
}


class StageEvent(BaseModel):
    """The run moved on. These are stored, so they never hold prompt or response text."""

    type: Literal["stage"] = "stage"
    at_ms: int
    state: RunState
    detail: str


Then = Literal["retry", "repair", "fallback", "default", "stop"]
"""What follows a failure. `default` is for a classifier: the default category counts."""


class FailureEvent(BaseModel):
    """A call or a response was not usable. Stored even when a later attempt succeeds."""

    type: Literal["failure"] = "failure"
    at_ms: int
    kind: str
    model: str
    detail: str
    then: Then


class CategoryEvent(BaseModel):
    """What the request counts as, when a classifier chooses the model."""

    type: Literal["category"] = "category"
    at_ms: int
    category: str
    by_default: bool = Field(description="The default counts, as the classifier chose none.")
    classifier: str
    detail: str


class WarningEvent(BaseModel):
    """The run came near one of its limits. Said once for each limit."""

    type: Literal["warning"] = "warning"
    at_ms: int
    limit: Literal["input_tokens", "output_tokens", "steps", "tool_calls", "time", "cost"]
    detail: str


class ApprovalEvent(BaseModel):
    """A policy waits for a person. Shown to whoever runs the harness and not stored."""

    type: Literal["approval"] = "approval"
    approval_id: uuid.UUID
    escalated: bool = Field(description="A reviewer decides, not whoever runs the harness.")
    policy: str
    stage: GuardrailStage
    detail: str
    reason: str = Field(description="Why the model that judged decided this. Empty if none did.")
    text: str = Field(description="What the policy is about, as it is now.")


class DeltaEvent(BaseModel):
    """Provisional text. Only the result holds an accepted response."""

    type: Literal["delta"] = "delta"
    text: str
    thinking: bool


class ResetEvent(BaseModel):
    """Discard the provisional text: another attempt is starting."""

    type: Literal["reset"] = "reset"


Step = StageEvent | FailureEvent | WarningEvent | CategoryEvent | PolicyEvent | ToolEvent
Emit = Callable[
    [Step | DeltaEvent | ResetEvent | ToolCallEvent | ToolResultEvent | ApprovalEvent], None
]


Verdict = Literal["approved", "declined", "unanswered", "nobody"]
"""What came of asking a reviewer. `nobody` is when there is none to ask."""
Escalate = Callable[[ApprovalEvent], Awaitable[Verdict]]
Guard = Callable[[ModelBinding, float], AbstractContextManager[None]]
"""Goes around each model call, given its attempt timeout. It may refuse, as `circuit.py` does."""
Timed = Callable[[ModelBinding, float | None], None]
"""Told how many seconds a model took to answer a request, or None when it failed to."""
_REVIEWED: dict[Verdict, str] = {
    "approved": "A reviewer let it through.",
    "declined": "A reviewer stopped it.",
    "unanswered": "No reviewer answered in time.",
    "nobody": "There was nobody else to review it.",
}


@dataclass
class Outcome:
    state: RunState = RunState.assembling_context
    output: str | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    # The part of the input that came from the provider's cache. None when none of them said.
    cached_tokens: int | None = None
    # At list prices. None when nothing was counted, or a call's price or tokens are not known.
    cost_usd: float | None = None
    first_token_ms: int | None = None
    duration_ms: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    cut_off: bool = False
    error_code: str | None = None
    error_message: str | None = None
    steps: list[Step] = field(default_factory=list)


_NO_VERDICT = "Its answer was not a verdict."


class _Stop(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message


class Engine:
    def __init__(
        self,
        config: HarnessConfig,
        providers: Mapping[ProviderName, Provider],
        emit: Emit,
        *,
        toolbox: Toolbox,
        approve: Approve,
        escalate: Escalate,
        guard: Guard | None = None,
        timed: Timed | None = None,
    ) -> None:
        self._config = config
        self._providers = providers
        self._emit = emit
        self._toolbox = toolbox
        self._approve = approve
        self._escalate = escalate
        self._guard = guard if config.reliability.circuit_breaker else None
        self._timed = timed or (lambda _binding, _seconds: None)
        # The model that is answering, and how long it has worked on this request.
        self._answering: ModelBinding | None = None
        self._worked = 0.0
        self._deadline = asyncio.timeout(config.limits.max_wall_clock_seconds)
        self._withhold = withholds_output(config)
        self._per_token = characters_per_token(config)
        self._started = time.monotonic()
        self._state: RunState | None = None
        # The most that all calls so far can have cost, counting broken ones as if used in full.
        self._spent_at_most = 0.0
        self._unpriced = False
        self._warned: set[str] = set()
        self.outcome = Outcome()

    async def run(
        self,
        prepared: Prepared,
        candidates: Sequence[ModelBinding],
        reason: str,
        decisions: Sequence[PolicyEvent] = (),
    ) -> Outcome:
        """`decisions` are those code already made about the request, which `prepared` reflects.

        Without `candidates`, the harness's classifier chooses, once the policies let it read.
        """
        limits = self._config.limits
        out = self.outcome
        try:
            async with self._deadline:
                await self._screened(prepared, decisions)
                self._enter(RunState.assembling_context, _context_summary(prepared))
                if not candidates:
                    candidates, reason = await self._classified(prepared)
                self._enter(RunState.routing, f"{candidates[0].model}: {reason}.")
                out.output = await self._answer(prepared, candidates)
                self._watch_time()
            done = "Accepted."
            if out.cut_off:
                done = "Accepted, but the model reached the output limit and was cut off."
            self._enter(RunState.completed, done)
        except _Stop as stop:
            self._end(RunState.failed, stop.code, stop.message)
        except TimeoutError:
            if self._state == RunState.running and self._answering:
                self._timed(self._answering, None)
            self._end(
                RunState.timed_out,
                "run_timeout",
                f"The run passed its limit of {limits.max_wall_clock_seconds:g} seconds. "
                "You can raise the run time under Execution limits.",
            )
        except asyncio.CancelledError:
            self._end(RunState.cancelled, "cancelled", "Stopped.")
        finally:
            out.duration_ms = self._now()
        return out

    def _now(self) -> int:
        return round((time.monotonic() - self._started) * 1000)

    def _step(self, step: Step) -> None:
        self.outcome.steps.append(step)
        self._emit(step)

    def _watch(
        self,
        limit: Literal["input_tokens", "output_tokens", "steps", "tool_calls", "time", "cost"],
        used: float,
        most: float,
        detail: str,
    ) -> None:
        """Warn, the first time, once `used` reaches the harness's share of `most`."""
        if limit in self._warned or used * 100 < most * self._config.limits.warn_at_percent:
            return
        self._warned.add(limit)
        self._step(WarningEvent(at_ms=self._now(), limit=limit, detail=detail))

    def _watch_time(self) -> None:
        ends = self._deadline.when()
        if ends is None:
            return
        most = self._config.limits.max_wall_clock_seconds
        # From the deadline, which leaves out the time a person took to decide.
        used = most - (ends - asyncio.get_running_loop().time())
        self._watch("time", used, most, f"{used:.1f} of {most:g} seconds of run time used.")

    def _enter(self, state: RunState, detail: str) -> None:
        if state not in _NEXT.get(self._state, set()):
            raise RuntimeError(f"a run cannot go from {self._state} to {state}")
        self._state = self.outcome.state = state
        self._step(StageEvent(at_ms=self._now(), state=state, detail=detail))

    def _end(self, state: RunState, code: str, message: str) -> None:
        self.outcome.error_code = code
        self.outcome.error_message = message
        self._enter(state, message)

    async def _screened(self, prepared: Prepared, decisions: Sequence[PolicyEvent]) -> None:
        """Finish what `screen` began: ask a person, then have a model judge the rest."""
        given: dict[GuardrailStage, JsonValue] = {
            GuardrailStage.input: prepared.request,
            GuardrailStage.context: prepared.added,
        }
        for stage, value in given.items():
            await self._decided([d for d in decisions if d.stage == stage], value)
        for stage, value in given.items():
            if value is not None:
                await self._judged(stage, value)

    async def _decided(
        self, decisions: Sequence[PolicyEvent], about: JsonValue, reason: str = ""
    ) -> None:
        """Record decisions and act on them. Raises `_Stop` when the run may not go on."""
        blocked = any(d.decision == "blocked" for d in decisions)
        for decision in decisions:
            self._step(decision.model_copy(update={"at_ms": self._now()}))
            if decision.decision == "blocked":
                raise _Stop("policy_blocked", f"Blocked by “{decision.policy}”. {decision.detail}")
            if decision.decision in ("held", "escalated") and not blocked:
                await self._hold(decision, about, reason)

    async def _hold(self, held: PolicyEvent, about: JsonValue, reason: str) -> None:
        """Let a person decide on what a policy found."""
        escalated = held.decision == "escalated"
        question = ApprovalEvent(
            approval_id=uuid.uuid4(),
            escalated=escalated,
            policy=held.policy,
            stage=held.stage,
            detail=held.detail,
            reason=reason,
            text=_readable(about),
        )
        self._emit(question)
        if escalated:
            verdict = await self._paused(
                f"“{held.policy}” needs a reviewer to decide.", self._escalate(question)
            )
            approved, said = verdict == "approved", _REVIEWED[verdict]
        else:
            approved = await self._paused(
                f"“{held.policy}” needs a person to decide.", self._approve(question.approval_id)
            )
            said = "A person let it through." if approved else "No person let it through."
        self._step(
            held.model_copy(
                update={
                    "at_ms": self._now(),
                    "decision": "approved" if approved else "declined",
                    "judged_by": None,
                    "detail": said,
                }
            )
        )
        if not approved:
            why = said if escalated else "No one approved it."
            raise _Stop("policy_blocked", f"Stopped at “{held.policy}”. {held.detail} {why}")

    async def _judged(
        self,
        stage: GuardrailStage,
        data: JsonValue,
        about: JsonValue = None,
        *,
        kinds: Collection[str] = JUDGED_KINDS,
    ) -> None:
        """Have a model judge `data`. A person who is asked sees `about`, or else the same."""
        for policy in policies(self._config, stage, judged=True):
            if policy.kind in kinds:
                event, reason = await self._judge(policy, data)
                await self._decided([event], data if about is None else about, reason)

    async def _judge(self, policy: Guardrail, data: JsonValue) -> tuple[PolicyEvent, str]:
        """One judgement. When there is none to be had, the policy counts as broken."""
        binding = self._binding(self._config.guardrails.judge)
        text, problem = await self._opinion(
            binding, judge.ask(policy, data), judge.VERDICT, f"“{policy.id}”"
        )
        verdict = judge.read(text) if text is not None else None
        if verdict is None:
            return judged(policy, binding.model, None, problem or _NO_VERDICT), ""
        return judged(policy, binding.model, verdict.breaks), verdict.reason

    async def _classified(self, prepared: Prepared) -> tuple[list[ModelBinding], str]:
        """Have the classifier sort the request. Returns the models to try, and why."""
        models = self._config.models
        binding = self._binding(models.classifier)
        choice, problem, kind = None, "", "output_invalid"
        try:
            text = await self._structured(
                binding,
                classify.ask(models.categories, prepared.request),
                classify.answer_schema(models.categories),
                (RunState.classifying, "which category this is"),
            )
            choice = classify.read(text, models.categories)
            if choice is None:
                problem = f"{binding.model} did not answer with one of the categories."
        except ProviderError as error:
            problem, kind = error.message, error.kind
        if problem:
            self._failed(binding, kind, problem, "default")
        chosen = choice.category if choice else None
        default = models.category(models.default_category)
        category = models.category(chosen) or default
        if category is None or default is None:
            raise RuntimeError("a classifier needs a default category")
        if chosen:
            why = f"{binding.model} chose this category."
        elif choice:
            why = f"{binding.model} was not sure, so the default category counts."
        else:
            why = f"{binding.model} gave no usable answer, so the default category counts."
        self._step(
            CategoryEvent(
                at_ms=self._now(),
                category=category.name,
                by_default=chosen is None,
                classifier=binding.model,
                detail=why,
            )
        )
        # The author trusts the default with any request, so its model also stands in for others.
        to_try = [self._binding(category.use)]
        reason = f"“{category.name}” uses {category.use}"
        if default.use != category.use:
            to_try.append(self._binding(default.use))
            reason += f". If it fails, {default.use} answers, as for “{default.name}”"
        return to_try, reason

    async def assess(self, criterion: str, data: JsonValue) -> Judgement:
        """Have the harness's scoring model judge an answer, within the limits of one run.

        For an engine that runs nothing else, so that scoring never counts as part of the run.
        """
        binding = self._binding(self._config.evaluation.judge)
        verdict = None
        try:
            async with self._deadline:
                text, problem = await self._opinion(
                    binding, judge.assess(criterion, data), judge.ASSESSMENT, "the answer"
                )
            if text is not None:
                verdict = judge.read_assessment(text)
                problem = "" if verdict else _NO_VERDICT
        except _Stop as stop:
            problem = stop.message
        except TimeoutError:
            problem = f"It took over {self._config.limits.max_wall_clock_seconds:g} seconds."
        return self.assessment(verdict, problem)

    def assessment(self, verdict: tuple[bool, str] | None, problem: str) -> Judgement:
        """The verdict, with what it took to get it."""
        return Judgement(
            model=self._binding(self._config.evaluation.judge).model,
            holds=verdict[0] if verdict else None,
            reason=verdict[1] if verdict else None,
            problem=problem,
            input_tokens=self.outcome.input_tokens,
            output_tokens=self.outcome.output_tokens,
            cost_usd=self.outcome.cost_usd,
        )

    def _binding(self, chosen: str | None) -> ModelBinding:
        return next(b for b in self._config.models.bindings if b.id == chosen)

    async def _opinion(
        self, binding: ModelBinding, messages: list[Message], schema: JsonObject, about: str
    ) -> tuple[str | None, str]:
        """What a model that judges wrote, or None and why there is nothing."""
        try:
            return await self._structured(binding, messages, schema, (RunState.judging, about)), ""
        except ProviderError as error:
            return None, error.message

    async def _structured(
        self,
        binding: ModelBinding,
        messages: list[Message],
        schema: JsonObject,
        aside: tuple[RunState, str],
    ) -> str:
        """What a model wrote when asked for an answer in this shape. Nothing has checked it."""
        talk = _Talk(messages, math.ceil(sum(len(m.text) for m in messages) / self._per_token))
        if talk.estimated > self._config.limits.max_input_tokens:
            raise ProviderError(FailureKind.context_overflow, "The text is over the input limit.")
        held = self._provider(binding).holds_to(schema, with_tools=False)
        if not held:
            talk = talk.told(_schema_instruction(schema), self._per_token)
        reply = await self._call(binding, talk, (), schema if held else None, aside=aside)
        return reply.text

    def _failed(
        self,
        binding: ModelBinding,
        kind: str,
        detail: str,
        then: Then,
    ) -> None:
        self._step(
            FailureEvent(
                at_ms=self._now(), kind=kind, model=binding.model, detail=detail, then=then
            )
        )
        aside = then == "default" or self._state in (RunState.judging, RunState.classifying)
        if then != "stop" and not aside:
            self._emit(ResetEvent())

    async def _answer(self, prepared: Prepared, candidates: Sequence[ModelBinding]) -> str:
        """An accepted response from the first candidate that gives one."""
        talk = _Talk(list(prepared.messages), prepared.estimated_tokens)
        for index, binding in enumerate(candidates):
            last = index == len(candidates) - 1
            falls_back = not last and self._config.models.strategy in (
                "ordered_fallback",
                "cheapest",
                "fastest",
                "classified",
            )
            self._answering, self._worked = binding, 0.0
            try:
                accepted = await self._ask(binding, talk, last=last)
            except ProviderError as error:
                # One that was not called shows nothing new.
                if error.kind != FailureKind.circuit_open:
                    self._timed(binding, None)
                self._failed(
                    binding, error.kind, error.message, "fallback" if falls_back else "stop"
                )
                if not falls_back:
                    raise _Stop(error.kind, error.message) from None
                continue
            if accepted is not None:
                # A model that takes over can find part of the work done, so only the first counts.
                if index == 0:
                    self._timed(binding, self._worked)
                return await self._reviewed(accepted, prepared, talk)
        raise RuntimeError("the last candidate neither answered nor stopped the run")

    async def _reviewed(self, text: str, prepared: Prepared, talk: "_Talk") -> str:
        """The response after the output policies. Raises `_Stop` when one blocks it."""
        kept, decisions = await asyncio.to_thread(review, self._config, text)
        await self._decided(decisions, kept)
        out = self._config.output
        if kept != text and out.format == "json" and out.json_schema is not None:
            problems = await asyncio.to_thread(check, kept, out.json_schema)
            if problems:
                raise _Stop(
                    "policy_blocked",
                    "Redacting the response left it not matching its schema, so it was refused. "
                    + " ".join(problems),
                )
        request = prepared.request["user_message"]
        await self._judged(
            GuardrailStage.output,
            {"user_message": request, "response": kept},
            kept,
            kinds={"domain_restriction"},
        )
        conversation: list[JsonValue] = [{"role": m.role, "text": m.text} for m in talk.messages]
        await self._judged(
            GuardrailStage.output,
            {"conversation": conversation, "response": kept},
            kept,
            kinds={"unsupported_claims"},
        )
        return kept

    def _provider(self, binding: ModelBinding) -> Provider:
        provider = self._providers.get(binding.provider)
        if provider is None:
            raise ProviderError(
                FailureKind.request_refused,
                f"{binding.model} cannot be called: this server has its provider turned off.",
            )
        return provider

    async def _ask(self, binding: ModelBinding, shared: "_Talk", *, last: bool) -> str | None:
        """The accepted response, or None when it is invalid and the next model should try."""
        out = self._config.output
        schema = out.json_schema if out.format == "json" else None
        tools = self._toolbox.specs()
        provider = self._provider(binding)
        held = schema is None or provider.holds_to(schema, with_tools=bool(tools))
        talk = shared
        if schema is not None and not held:
            talk = shared.told(_schema_instruction(schema), self._per_token)
        repairs = out.max_repair_attempts if out.on_invalid == "retry_with_feedback" else 0
        while True:
            asked = time.monotonic()
            reply = await self._call(binding, talk, tools, schema if held else None)
            self._worked += time.monotonic() - asked
            if reply.calls:
                self._emit(ResetEvent())
                before = len(talk.messages)
                await self._use_tools(reply, talk)
                if talk is not shared:
                    # What a tool did stays done, so the next model has to know about it.
                    shared.messages += talk.messages[before:]
                    shared.estimated = talk.estimated
                continue
            text = reply.text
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
                if not held and tools and provider.holds_to(schema, with_tools=False):
                    # The model has what it needs by now, so this time it is held to the schema.
                    talk, tools, held = shared.copy(), (), True
                else:
                    # What was sent before stays as it was, which a replayed response relies on.
                    talk = talk.copy()
                talk.add(Message("assistant", text, replay=reply.replay), self._per_token)
                talk.add(Message("user", feedback), self._per_token)
            elif out.on_invalid == "fallback_model" and not last:
                self._failed(binding, "output_invalid", detail, "fallback")
                self._timed(binding, None)
                return None
            else:
                self._failed(binding, "output_invalid", detail, "stop")
                self._timed(binding, None)
                raise _Stop("output_invalid", f"The response was refused. {detail}")

    async def _use_tools(self, reply: "_Reply", talk: "_Talk") -> None:
        """Handle every call the model asked for, and add the answers to the conversation."""
        asked = Message("assistant", reply.text, calls=tuple(reply.calls), replay=reply.replay)
        talk.add(asked, self._per_token)
        limits = self._config.limits
        for call in reply.calls:
            if self.outcome.tool_calls >= limits.max_tool_calls:
                raise _Stop(
                    "tool_limit",
                    f"The run reached its limit of {limits.max_tool_calls} tool calls.",
                )
            self.outcome.tool_calls += 1
            used = self.outcome.tool_calls
            # With a limit of one, every use of it would warn.
            if limits.max_tool_calls > 1:
                detail = f"{used} of {limits.max_tool_calls} tool calls used."
                self._watch("tool_calls", used, limits.max_tool_calls, detail)
            answer = await self._use_tool(call)
            failed = answer.event.status != "done"
            told = Message("tool", answer.text, tool=call.name, failed=failed)
            talk.add(told, self._per_token)
        if talk.estimated > limits.max_input_tokens:
            raise _Stop(
                "context_too_large",
                f"With the tools' answers the prompt is about {talk.estimated:,} tokens, over the "
                f"{limits.max_input_tokens:,} allowed.",
            )

    async def _use_tool(self, call: ToolCall) -> Answer:
        checked = await self._toolbox.check(call)
        if isinstance(checked, Answer):
            await self._decided(checked.decisions, call.arguments)
            self._step(checked.event.model_copy(update={"at_ms": self._now()}))
            return checked
        tool = checked.tool
        self._enter(RunState.tool_pending, f"The model asked for {tool.name}.")
        sent: JsonObject = {"tool": tool.name, "input": checked.arguments}
        await self._decided(checked.decisions, sent)
        # The model wrote the input itself, so only the answer can bring in someone else's orders.
        await self._judged(GuardrailStage.tool, sent, kinds={"domain_restriction"})
        if self._state != RunState.tool_pending:
            self._enter(RunState.tool_pending, "The policies let the call go on.")
        call_id = uuid.uuid4()
        needs_approval = tool.approval == "always" or tool.effect == "consequential"
        self._emit(
            ToolCallEvent(
                call_id=call_id,
                tool=tool.name,
                arguments=checked.arguments,
                needs_approval=needs_approval,
            )
        )
        approved = None
        if needs_approval:
            approved = await self._paused(
                f"{tool.name} needs a person's approval.", self._approve(call_id)
            )
            self._enter(RunState.tool_pending, "Approved." if approved else "Not approved.")
        if approved is False:
            answer = declined(tool)
        else:
            answer = await self._toolbox.use(checked, call_id, approved=approved)
        self._step(answer.event.model_copy(update={"at_ms": self._now()}))
        if answer.event.status == "done":
            got: JsonObject = {"tool": tool.name, "answer": answer.text}
            await self._decided(answer.decisions, got)
            await self._judged(GuardrailStage.tool, got)
        self._emit(ToolResultEvent(call_id=call_id, text=answer.text))
        return answer

    async def _paused[T](self, why: str, answer: Awaitable[T]) -> T:
        """Wait for a person."""
        self._enter(RunState.waiting_for_approval, why)
        # Thinking it over does not use up the run's time.
        loop = asyncio.get_running_loop()
        ends = self._deadline.when()
        left = None if ends is None else ends - loop.time()
        self._deadline.reschedule(None)
        given = await answer
        self._deadline.reschedule(None if left is None else loop.time() + left)
        return given

    async def _call(
        self,
        binding: ModelBinding,
        talk: "_Talk",
        tools: tuple[ToolSpec, ...],
        schema: JsonObject | None,
        *,
        aside: tuple[RunState, str] | None = None,
    ) -> "_Reply":
        """One response, retrying the kinds of failure the harness allows.

        `aside` is for a question of the harness itself, instead of the request: the state to be in,
        and what the question is about.
        """
        rel = self._config.reliability
        request = ModelRequest(
            binding=binding,
            messages=list(talk.messages),
            max_output_tokens=output_tokens(self._config, binding),
            estimated_input_tokens=tokens_for(self._config, binding, talk.estimated),
            tools=tools,
            output_schema=schema,
        )
        attempt = 1
        while True:
            if self.outcome.model_calls >= self._config.limits.max_steps:
                raise _Stop(
                    "step_limit",
                    f"The run reached its limit of {self._config.limits.max_steps} model calls.",
                )
            again = f", attempt {attempt} of {rel.max_attempts}" if attempt > 1 else ""
            guard = self._guard(binding, rel.attempt_timeout_seconds) if self._guard else None
            try:
                with guard or nullcontext():
                    self._afford(request)
                    self.outcome.model_calls += 1
                    self._watch_call(request, answering=aside is None)
                    if aside is not None:
                        state, about = aside
                        self._enter(state, f"Asking {binding.model} about {about}{again}.")
                    else:
                        said = f"Asking {binding.model}{again}."
                        if self._withhold:
                            said += " Its text is held back until the policies pass."
                        self._enter(RunState.running, said)
                    return await self._attempt(request, answering=aside is None)
            except ProviderError as error:
                if attempt >= rel.max_attempts or not error.retryable(rel.retry_on):
                    raise
                self._failed(binding, error.kind, error.message, "retry")
            wait = min(rel.max_backoff_ms, rel.initial_backoff_ms * 2 ** (attempt - 1)) / 1000
            if rel.jitter:
                wait *= random.uniform(0.5, 1)  # noqa: S311
            await asyncio.sleep(wait)
            attempt += 1

    def _watch_call(self, request: ModelRequest, *, answering: bool) -> None:
        limits, calls = self._config.limits, self.outcome.model_calls
        self._watch_time()
        if limits.max_steps > 1:
            detail = f"{calls} of {limits.max_steps} model calls used."
            self._watch("steps", calls, limits.max_steps, detail)
        if answering:
            size, most = request.estimated_input_tokens, limits.max_input_tokens
            detail = f"The prompt is about {size:,} of {most:,} input tokens."
            self._watch("input_tokens", size, most, detail)

    def _afford(self, request: ModelRequest) -> None:
        """Set aside the most this call can cost, or stop the run when the cap has no room."""
        most = call_cost(request.binding, request.estimated_input_tokens, request.max_output_tokens)
        cap = self._config.limits.max_cost_usd
        if cap is not None and most is not None and self._spent_at_most + most > cap:
            raise _Stop(
                "cost_limit",
                f"Another call to {request.binding.model} could take this run past its limit of "
                f"${cap:g}. It can cost up to ${most:.4f}, after about ${self._spent_at_most:.4f} "
                "so far. Raise the cost limit, or lower the output limit.",
            )
        self._spent_at_most += most or 0

    def _count(self, request: ModelRequest, used: Finished) -> None:
        out, binding = self.outcome, request.binding
        out.input_tokens = _add(out.input_tokens, used.input_tokens)
        out.output_tokens = _add(out.output_tokens, used.output_tokens)
        out.cached_tokens = _add(out.cached_tokens, used.cached_tokens)
        cost = call_cost(
            binding,
            used.input_tokens,
            used.output_tokens,
            cached=used.cached_tokens,
            cache_written=used.cache_write_tokens,
        )
        if cost is None:
            self._unpriced = True
        else:
            most = call_cost(binding, request.estimated_input_tokens, request.max_output_tokens)
            self._spent_at_most += cost - (most or 0)
        out.cost_usd = None if self._unpriced else (out.cost_usd or 0) + (cost or 0)
        if cap := self._config.limits.max_cost_usd:
            spent = self._spent_at_most
            detail = f"Up to about ${spent:.4f} of ${cap:g} spent, at list prices."
            self._watch("cost", spent, cap, detail)

    async def _attempt(self, request: ModelRequest, *, answering: bool) -> "_Reply":
        out = self.outcome
        cut_off = False
        if answering:
            out.provider, out.model = request.binding.provider, request.binding.model
        parts: list[str] = []
        calls: list[ToolCall] = []
        replay: Replay | None = None
        written: int | None = None
        began = False
        limit = self._config.reliability.attempt_timeout_seconds
        try:
            async with (
                asyncio.timeout(limit),
                aclosing(self._providers[request.binding.provider].stream(request)) as stream,
            ):
                async for given in stream:
                    part = sound(given, request.binding.model)
                    began = True
                    if isinstance(part, Delta):
                        if answering and out.first_token_ms is None:
                            out.first_token_ms = self._now()
                        if not part.thinking:
                            parts.append(part.text)
                        if answering and not self._withhold:
                            self._emit(DeltaEvent(text=part.text, thinking=part.thinking))
                    elif isinstance(part, ToolCall):
                        calls.append(part)
                    elif isinstance(part, Finished):
                        self._count(request, part)
                        cut_off, written = part.cut_off, part.output_tokens
                        replay = part.replay
        except TimeoutError:
            raise ProviderError(
                FailureKind.provider_timeout,
                f"{request.binding.model} did not finish within {limit:g} seconds. A large model "
                "can need longer, above all on its first answer. You can raise the attempt "
                "timeout under Reliability.",
                # One that is still writing is slow, not unwell.
                answered=began,
            ) from None
        text = "".join(parts)
        if answering:
            out.cut_off = cut_off
            # When it was cut off, the end of the run says so.
            if written is not None and not cut_off:
                most = request.max_output_tokens
                detail = f"The answer took {written:,} of {most:,} output tokens."
                self._watch("output_tokens", written, most, detail)
        if cut_off and not calls and not text.strip():
            raise ProviderError(
                FailureKind.output_limit,
                f"{request.binding.model} used all of its {request.max_output_tokens:,} output "
                "tokens before it wrote an answer. Thinking counts too. Raise the output limit or "
                "lower the reasoning effort.",
            )
        # A provider may send calls that were never offered. Those are answered as unknown tools.
        return _Reply(text, calls, replay)


@dataclass
class _Reply:
    text: str
    calls: list[ToolCall]
    replay: Replay | None


@dataclass
class _Talk:
    """The conversation so far, and about how many tokens it is."""

    messages: list[Message]
    estimated: int

    def copy(self) -> "_Talk":
        return _Talk(list(self.messages), self.estimated)

    def add(self, message: Message, per_token: float) -> None:
        self.messages.append(message)
        size = len(message.text) + sum(
            len(c.name) + len(json.dumps(c.arguments)) for c in message.calls
        )
        self.estimated += math.ceil(size / per_token)

    def told(self, instruction: str, per_token: float) -> "_Talk":
        """A copy whose system message also holds `instruction`."""
        first, *others = self.messages
        system = replace(first, text=f"{first.text}\n\n{instruction}".strip())
        return _Talk([system, *others], self.estimated + math.ceil(len(instruction) / per_token))


def _readable(value: JsonValue) -> str:
    """For a person to read. A single text is shown without its label."""
    if isinstance(value, dict) and len(value) == 1:
        [value] = value.values()
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)


def _schema_instruction(schema: JsonObject) -> str:
    text = json.dumps(schema, ensure_ascii=False)
    return f"When you give your final answer, write only JSON that matches this schema:\n{text}"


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
