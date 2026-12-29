"""Runs harnesses in the background of a request: limits how many, stops them, records them."""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Container,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.db import storable, storable_fields
from tyrantera.core.errors import NotFound, TooManyRequests
from tyrantera.core.queue import LeaseLost
from tyrantera.core.vault import Vault
from tyrantera.harness import credentials
from tyrantera.harness.domain.config import HarnessConfig, JsonObject, ModelBinding
from tyrantera.harness.domain.config import Provider as ProviderName
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.reviews import Announce, Review, Reviews
from tyrantera.harness.runtime.circuit import Circuits
from tyrantera.harness.runtime.engine import (
    ApprovalEvent,
    CategoryEvent,
    DeltaEvent,
    Engine,
    FailureEvent,
    Outcome,
    ResetEvent,
    RunState,
    StageEvent,
    Step,
    Verdict,
    WarningEvent,
)
from tyrantera.harness.runtime.guardrails import PolicyEvent
from tyrantera.harness.runtime.http_tool import HttpTools
from tyrantera.harness.runtime.prepare import Prepared
from tyrantera.harness.runtime.provider import Provider
from tyrantera.harness.runtime.recorded import RecordedRequest
from tyrantera.harness.runtime.speed import Speeds
from tyrantera.harness.runtime.toolbox import (
    Keys,
    Toolbox,
    ToolCallEvent,
    ToolEvent,
    ToolResultEvent,
    nothing,
)

logger = logging.getLogger(__name__)


class RunOut(BaseModel):
    id: uuid.UUID
    revision: int
    stage: str | None = Field(
        description="The stage that was asked to run. Null when a revision was."
    )
    access_key_id: uuid.UUID | None = Field(
        description="The key of the application that asked. Null when a person did."
    )
    status: RunState
    provider: str | None
    model: str | None
    model_calls: int | None = Field(
        description="Null when the server stopped before it could say how many."
    )
    input_tokens: int | None = Field(description="As the provider counted, over all calls.")
    output_tokens: int | None
    cached_tokens: int | None = Field(
        description="The part of the input that the provider had cached. Null when it did not say."
    )
    cost_usd: float | None = Field(
        description="Estimated from the tokens and list prices, not what was billed. A call that "
        "broke off is not in it. Null when a price or a count is not known."
    )
    first_token_ms: int | None
    duration_ms: int
    cut_off: bool = Field(description="The model reached the output limit.")
    error_code: str | None
    error_message: str | None
    steps: list[Step]
    started_at: datetime

    @classmethod
    def build(cls, run: HarnessRun) -> "RunOut":
        return cls.model_validate(run, from_attributes=True)


class StartedEvent(BaseModel):
    """Always the first event."""

    type: Literal["started"] = "started"
    run_id: uuid.UUID


class ResultEvent(BaseModel):
    """Always the last event."""

    type: Literal["result"] = "result"
    run: RunOut
    recorded: bool = Field(description="False when the run could not be saved to the history.")
    output: str | None = Field(description="The accepted response. Null unless completed.")
    failure_message: str = Field(description="What the harness says to its user on failure.")


RunEvent = (
    StartedEvent
    | StageEvent
    | FailureEvent
    | WarningEvent
    | CategoryEvent
    | PolicyEvent
    | ToolEvent
    | ToolCallEvent
    | ToolResultEvent
    | ApprovalEvent
    | DeltaEvent
    | ResetEvent
    | ResultEvent
)


class RunMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    text: str


class RunContent(BaseModel):
    messages: list[RunMessage] = Field(description="The first request, as the model got it.")
    output: str | None
    request: RecordedRequest | None = Field(
        default=None,
        description="What the run was asked, to ask it again. Null for runs from before this was "
        "stored.",
    )


APPROVAL_SECONDS = 600
# The answer waits for its record, so a database that hangs must not hold it for long.
RECORD_SECONDS = 10
WithKeys = Callable[[Keys], Provider]
# Writes about a run in the transaction that records it. When it raises, nothing is recorded.
Settle = Callable[[AsyncSession, ResultEvent], Awaitable[None]]


@dataclass(frozen=True)
class _Waiting:
    workspace_id: uuid.UUID
    harness_id: uuid.UUID
    run_id: uuid.UUID
    user_id: uuid.UUID
    decided: asyncio.Future[bool]


@runtime_checkable
class Claim(Protocol):
    """Held by a call that may be repeated, so that it runs once."""

    def held(self) -> AbstractAsyncContextManager[None]: ...

    async def settle(self, session: AsyncSession, result: ResultEvent) -> None: ...


class RunRequest(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    workspace_id: uuid.UUID
    harness_id: uuid.UUID
    user_id: uuid.UUID | None = Field(description="Who asked. None when an application did.")
    access_key_id: uuid.UUID | None = None
    claim: Claim | None = Field(
        default=None, description="With one, the run goes on when nobody is listening any more."
    )
    revision: int
    stage: str | None = None
    config: HarnessConfig
    prepared: Prepared
    candidates: Sequence[ModelBinding] = Field(description="Empty when a classifier chooses.")
    reason: str
    decisions: Sequence[PolicyEvent] = ()
    recorded: RecordedRequest = Field(description="Stored only if the harness stores content.")


async def nobody_to_ask(_: uuid.UUID) -> bool:
    """Declines what needs approval, where no person is there to give it."""
    return False


async def nobody_to_review(_: ApprovalEvent) -> Verdict:
    return "nobody"


class Runner:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        providers: Mapping[ProviderName, Provider],
        *,
        tools: HttpTools,
        vault: Vault | None,
        max_concurrent: int,
        circuits: Circuits,
        with_keys: Mapping[ProviderName, WithKeys] | None = None,
        announce: Announce | None = None,
    ) -> None:
        """`providers` serve every workspace. `with_keys` make one with a workspace's own keys."""
        self._sessionmaker = sessionmaker
        self.providers = providers
        self.with_keys = with_keys or {}
        self.tools = tools
        self._vault = vault
        self._waiting: dict[uuid.UUID, _Waiting] = {}
        self.reviews = Reviews(sessionmaker, announce)
        self._max_concurrent = max_concurrent
        self._circuits = circuits
        self.speeds = Speeds()
        self._active: Counter[uuid.UUID] = Counter()
        self._tasks: set[asyncio.Task[None]] = set()
        self._records: set[asyncio.Task[bool]] = set()

    def _keys(self, workspace_id: uuid.UUID) -> Keys:
        return partial(credentials.signer, self._sessionmaker, self._vault, workspace_id)

    def toolbox(
        self,
        workspace_id: uuid.UUID,
        config: HarnessConfig,
        acting: Callable[[], Awaitable[None]] = nothing,
    ) -> Toolbox:
        """The tools of a harness, with the API keys of its own workspace."""
        return Toolbox(config, self.tools, self._keys(workspace_id), acting)

    def providers_for(self, workspace_id: uuid.UUID) -> Mapping[ProviderName, Provider]:
        keys = self._keys(workspace_id)
        return {**self.providers, **{name: make(keys) for name, make in self.with_keys.items()}}

    def start(
        self, request: RunRequest, gone: Callable[[], Awaitable[bool]]
    ) -> AsyncGenerator[RunEvent]:
        """Start now, and return the events. The run stops when `gone` says nobody is listening,
        unless it has a claim: then the caller may come back for the answer."""
        if self._active[request.workspace_id] >= self._max_concurrent:
            raise TooManyRequests(
                f"This workspace already has {self._max_concurrent} runs going. Wait for one.",
                code="too_many_runs",
            )
        events: asyncio.Queue[RunEvent | None] = asyncio.Queue()
        claim = request.claim
        run = self._run(request, events) if claim is None else self._claimed(claim, request, events)
        task = asyncio.create_task(run)
        self._active[request.workspace_id] += 1
        self._tasks.add(task)

        def finished(done: asyncio.Task[None]) -> None:
            self._active[request.workspace_id] -= 1
            self._tasks.discard(done)
            events.put_nowait(None)
            if not done.cancelled() and (error := done.exception()):
                logger.error("run crashed", exc_info=error)

        task.add_done_callback(finished)
        return self._events(None if claim else task, events, gone)

    def full(self) -> list[uuid.UUID]:
        """The workspaces that have as many runs going as they may."""
        return [w for w, active in self._active.items() if active >= self._max_concurrent]

    @contextmanager
    def place(self, workspace_id: uuid.UUID) -> Iterator[None]:
        """Counts towards the runs a workspace has going. Whoever asks looks at `full` first."""
        self._active[workspace_id] += 1
        try:
            yield
        finally:
            self._active[workspace_id] -= 1

    async def run(
        self,
        request: RunRequest,
        *,
        run_id: uuid.UUID,
        settle: Settle,
        acting: Callable[[], Awaitable[None]],
    ) -> None:
        """A run from a queue. It stops only when this is cancelled."""
        await self._run(request, asyncio.Queue(), run_id=run_id, settle=settle, acting=acting)

    def decide(
        self,
        *,
        workspace_id: uuid.UUID,
        run_id: uuid.UUID,
        call_id: uuid.UUID,
        user_id: uuid.UUID,
        harnesses: Container[uuid.UUID],
        approved: bool,
    ) -> None:
        """Answer for a waiting run. Only the person whose run it is has seen what it is about.

        `harnesses` are those that they may run now, which can be fewer than when it started.
        """
        waiting = self._waiting.get(call_id)
        if waiting is not None and waiting.harness_id not in harnesses:
            waiting = None
        if waiting is None or (waiting.workspace_id, waiting.run_id, waiting.user_id) != (
            workspace_id,
            run_id,
            user_id,
        ):
            raise NotFound("Nothing is waiting for this approval.")
        # Taken out at once, so a second answer cannot change the first.
        del self._waiting[call_id]
        if not waiting.decided.done():
            waiting.decided.set_result(approved)

    async def _wait_for_person(
        self, request: RunRequest, user_id: uuid.UUID, run_id: uuid.UUID, call_id: uuid.UUID
    ) -> bool:
        decided: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiting[call_id] = _Waiting(
            request.workspace_id, request.harness_id, run_id, user_id, decided
        )
        try:
            return await asyncio.wait_for(decided, timeout=APPROVAL_SECONDS)
        except TimeoutError:
            return False
        finally:
            self._waiting.pop(call_id, None)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        # A run that is stopped twice no longer waits for its own record.
        await asyncio.gather(*self._records, return_exceptions=True)

    async def _events(
        self,
        to_stop: asyncio.Task[None] | None,
        events: asyncio.Queue[RunEvent | None],
        gone: Callable[[], Awaitable[bool]],
    ) -> AsyncGenerator[RunEvent]:
        try:
            while True:
                try:
                    event = await asyncio.wait_for(events.get(), timeout=1)
                except TimeoutError:
                    # A model can think for minutes without a word, so writing would not show this.
                    if await gone():
                        return
                    continue
                if event is None:
                    return
                yield event
        finally:
            if to_stop is not None:
                to_stop.cancel()

    async def _claimed(
        self, claim: Claim, request: RunRequest, events: asyncio.Queue[RunEvent | None]
    ) -> None:
        async with claim.held():
            await self._run(request, events, settle=claim.settle)

    async def _run(
        self,
        request: RunRequest,
        events: asyncio.Queue[RunEvent | None],
        *,
        run_id: uuid.UUID | None = None,
        settle: Settle | None = None,
        acting: Callable[[], Awaitable[None]] = nothing,
    ) -> None:
        started = datetime.now(UTC)
        run_id = run_id or uuid.uuid4()
        events.put_nowait(StartedEvent(run_id=run_id))
        approve = nobody_to_ask
        if request.user_id is not None:
            approve = partial(self._wait_for_person, request, request.user_id, run_id)

        async def escalate(question: ApprovalEvent) -> Verdict:
            return await self.reviews.ask(
                Review(
                    about=question,
                    run_id=run_id,
                    workspace_id=request.workspace_id,
                    harness_id=request.harness_id,
                    revision=request.revision,
                    stage=request.stage,
                    user_id=request.user_id,
                    access_key_id=request.access_key_id,
                    asked_at=datetime.now(UTC),
                )
            )

        engine = Engine(
            request.config,
            self.providers_for(request.workspace_id),
            events.put_nowait,
            toolbox=self.toolbox(request.workspace_id, request.config, acting),
            approve=approve,
            escalate=escalate,
            guard=partial(self._circuits.call, request.workspace_id),
            timed=self.speeds.timer(request.workspace_id, request.config),
        )
        try:
            out = await engine.run(
                request.prepared, request.candidates, request.reason, request.decisions
            )
        except LeaseLost:
            raise
        except Exception:
            logger.exception("run failed unexpectedly", extra={"run_id": run_id})
            out = engine.outcome
            out.state, out.output = RunState.failed, None
            out.error_code, out.error_message = "internal_error", "Something failed on the server."
        run = HarnessRun(
            id=run_id,
            workspace_id=request.workspace_id,
            harness_id=request.harness_id,
            user_id=request.user_id,
            access_key_id=request.access_key_id,
            revision=request.revision,
            stage=request.stage,
            status=out.state,
            provider=out.provider,
            model=out.model,
            model_calls=out.model_calls,
            input_tokens=out.input_tokens,
            output_tokens=out.output_tokens,
            cached_tokens=out.cached_tokens,
            cost_usd=out.cost_usd,
            first_token_ms=out.first_token_ms,
            duration_ms=out.duration_ms,
            cut_off=out.cut_off,
            error_code=out.error_code,
            error_message=out.error_message and storable(out.error_message),
            steps=[storable_fields(s.model_dump(mode="json")) for s in out.steps],
            content=_content(request, out),
            started_at=started,
        )
        result = ResultEvent(
            run=RunOut.build(run),
            recorded=True,
            output=out.output,
            failure_message=(
                "" if out.output is not None else request.config.reliability.failure_message
            ),
        )
        # Stopping the run at this moment must not lose its record.
        record = asyncio.create_task(
            self._record(
                run,
                request.config.observability.retention_days,
                (lambda session: settle(session, result)) if settle else None,
            )
        )
        self._records.add(record)
        record.add_done_callback(self._records.discard)
        try:
            result.recorded = await asyncio.shield(record)
        except asyncio.CancelledError:
            # Whoever takes the work after this has to find it as it was left.
            await asyncio.wait({record})
            raise
        events.put_nowait(result)

    async def _record(
        self,
        run: HarnessRun,
        retention_days: int,
        settle: Callable[[AsyncSession], Awaitable[None]] | None = None,
    ) -> bool:
        expired = datetime.now(UTC) - timedelta(days=retention_days)
        try:
            async with asyncio.timeout(RECORD_SECONDS), self._sessionmaker() as session:
                if settle is not None:
                    await settle(session)
                # One that an application stopped has a record already, with less in it.
                await session.merge(run)
                await session.execute(
                    delete(HarnessRun).where(
                        HarnessRun.harness_id == run.harness_id, HarnessRun.started_at < expired
                    )
                )
                await session.commit()
        except LeaseLost:
            raise
        except Exception:
            # The answer is still worth returning, but the gap in the history is not hidden.
            logger.exception("run could not be recorded", extra={"run_id": run.id})
            return False
        return True


def _content(request: RunRequest, out: Outcome) -> JsonObject | None:
    """What to store, if the harness wants it. Text a policy blocked is never kept."""
    if not request.config.observability.capture_content or out.error_code == "policy_blocked":
        return None
    content = RunContent(
        messages=[
            RunMessage(role=m.role, text=storable(m.text)) for m in request.prepared.messages
        ],
        output=None if out.output is None else storable(out.output),
        request=request.recorded,
    )
    return content.model_dump(mode="json")
