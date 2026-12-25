"""Runs harnesses in the background of a request: limits how many, stops them, records them."""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.errors import TooManyRequests
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding
from tyrantera.harness.domain.config import Provider as ProviderName
from tyrantera.harness.models import HarnessRun
from tyrantera.harness.runtime.engine import (
    DeltaEvent,
    Engine,
    FailureEvent,
    ResetEvent,
    RunState,
    StageEvent,
    Step,
)
from tyrantera.harness.runtime.guardrails import PolicyEvent
from tyrantera.harness.runtime.prepare import Prepared
from tyrantera.harness.runtime.provider import Provider

logger = logging.getLogger(__name__)


class RunOut(BaseModel):
    id: uuid.UUID
    revision: int
    status: RunState
    provider: str | None
    model: str | None
    model_calls: int
    input_tokens: int | None = Field(description="As the provider counted, over all calls.")
    output_tokens: int | None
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


class ResultEvent(BaseModel):
    """Always the last event."""

    type: Literal["result"] = "result"
    run: RunOut
    recorded: bool = Field(description="False when the run could not be saved to the history.")
    output: str | None = Field(description="The accepted response. Null unless completed.")
    failure_message: str = Field(description="What the harness says to its user on failure.")


RunEvent = StageEvent | FailureEvent | PolicyEvent | DeltaEvent | ResetEvent | ResultEvent


class RunRequest(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    workspace_id: uuid.UUID
    harness_id: uuid.UUID
    user_id: uuid.UUID
    revision: int
    config: HarnessConfig
    prepared: Prepared
    candidates: Sequence[ModelBinding]
    reason: str
    decisions: Sequence[PolicyEvent] = ()


class Runner:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        providers: Mapping[ProviderName, Provider],
        *,
        max_concurrent: int,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.providers = providers
        self._max_concurrent = max_concurrent
        self._active: Counter[uuid.UUID] = Counter()
        self._tasks: set[asyncio.Task[None]] = set()

    def start(
        self, request: RunRequest, gone: Callable[[], Awaitable[bool]]
    ) -> AsyncGenerator[RunEvent]:
        """Start now, and return the events. The run stops when `gone` says nobody is listening."""
        if self._active[request.workspace_id] >= self._max_concurrent:
            raise TooManyRequests(
                f"This workspace already has {self._max_concurrent} runs going. Wait for one.",
                code="too_many_runs",
            )
        events: asyncio.Queue[RunEvent | None] = asyncio.Queue()
        task = asyncio.create_task(self._run(request, events))
        self._active[request.workspace_id] += 1
        self._tasks.add(task)

        def finished(done: asyncio.Task[None]) -> None:
            self._active[request.workspace_id] -= 1
            self._tasks.discard(done)
            events.put_nowait(None)
            if not done.cancelled() and (error := done.exception()):
                logger.error("run crashed", exc_info=error)

        task.add_done_callback(finished)
        return self._events(task, events, gone)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _events(
        self,
        task: asyncio.Task[None],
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
            task.cancel()

    async def _run(self, request: RunRequest, events: asyncio.Queue[RunEvent | None]) -> None:
        started = datetime.now(UTC)
        engine = Engine(request.config, self.providers, events.put_nowait)
        try:
            out = await engine.run(
                request.prepared, request.candidates, request.reason, request.decisions
            )
        except Exception:
            logger.exception("run failed unexpectedly")
            out = engine.outcome
            out.state, out.output = RunState.failed, None
            out.error_code, out.error_message = "internal_error", "Something failed on the server."
        run = HarnessRun(
            id=uuid.uuid4(),
            workspace_id=request.workspace_id,
            harness_id=request.harness_id,
            user_id=request.user_id,
            revision=request.revision,
            status=out.state,
            provider=out.provider,
            model=out.model,
            model_calls=out.model_calls,
            input_tokens=out.input_tokens,
            output_tokens=out.output_tokens,
            first_token_ms=out.first_token_ms,
            duration_ms=out.duration_ms,
            cut_off=out.cut_off,
            error_code=out.error_code,
            error_message=out.error_message,
            steps=[s.model_dump(mode="json") for s in out.steps],
            started_at=started,
        )
        result = RunOut.build(run)
        # Stopping the run at this moment must not lose its record.
        recorded = await asyncio.shield(
            self._record(run, request.config.observability.retention_days)
        )
        events.put_nowait(
            ResultEvent(
                run=result,
                recorded=recorded,
                output=out.output,
                failure_message=(
                    "" if out.output is not None else request.config.reliability.failure_message
                ),
            )
        )

    async def _record(self, run: HarnessRun, retention_days: int) -> bool:
        expired = datetime.now(UTC) - timedelta(days=retention_days)
        try:
            async with self._sessionmaker() as session:
                session.add(run)
                await session.execute(
                    delete(HarnessRun).where(
                        HarnessRun.harness_id == run.harness_id, HarnessRun.started_at < expired
                    )
                )
                await session.commit()
        except Exception:
            # The answer is still worth returning, but the gap in the history is not hidden.
            logger.exception("run could not be recorded")
            return False
        return True
