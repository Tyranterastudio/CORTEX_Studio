"""Runs a harness against its test cases in the background, one case at a time.

The database holds the state, so a page can be closed, any server process can stop an evaluation,
and one that died with its process is recognised by its heartbeat.
"""

import asyncio
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.db import storable, storable_fields
from tyrantera.core.errors import Invalid
from tyrantera.harness.domain.config import HarnessConfig, JsonObject
from tyrantera.harness.domain.evaluation import (
    CaseContent,
    Judgement,
    Observed,
    ResultStatus,
    judge,
)
from tyrantera.harness.models import Evaluation, EvaluationResult
from tyrantera.harness.runtime.engine import Engine, Outcome, RunState
from tyrantera.harness.runtime.guardrails import screen
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare
from tyrantera.harness.runtime.runner import Runner, nobody_to_ask, nobody_to_review
from tyrantera.harness.runtime.toolbox import ToolEvent

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 5
REASON_CHARACTERS = 2_000
STALE_AFTER = timedelta(seconds=60)


class EvaluationStatus(StrEnum):
    running = "running"
    completed = "completed"
    cancelled = "cancelled"
    interrupted = "interrupted"


def current_status(evaluation: Evaluation) -> EvaluationStatus:
    status = EvaluationStatus(evaluation.status)
    stale = evaluation.heartbeat_at < datetime.now(UTC) - STALE_AFTER
    return EvaluationStatus.interrupted if status == "running" and stale else status


class Evaluator:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], runner: Runner) -> None:
        self._sessionmaker = sessionmaker
        self._runner = runner
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def start(
        self, evaluation_id: uuid.UUID, workspace_id: uuid.UUID, config: HarnessConfig
    ) -> None:
        """Work through an evaluation that is already stored as running."""
        task = asyncio.create_task(self._run(evaluation_id, workspace_id, config))
        self._tasks[evaluation_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(evaluation_id, None))

    def cancel(self, evaluation_id: uuid.UUID) -> None:
        """Stop at once if it runs in this process. Others notice at their next heartbeat."""
        if task := self._tasks.get(evaluation_id):
            task.cancel()

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(
        self, evaluation_id: uuid.UUID, workspace_id: uuid.UUID, config: HarnessConfig
    ) -> None:
        ended = EvaluationStatus.interrupted
        work = asyncio.create_task(self._work(evaluation_id, workspace_id, config))
        beat = asyncio.create_task(self._beat(evaluation_id))
        try:
            # The heartbeat only ends when the evaluation was stopped from elsewhere.
            await asyncio.wait({work, beat}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                work.result()
                ended = EvaluationStatus.completed
        except Exception:
            logger.exception("evaluation failed unexpectedly")
        finally:
            for task in (work, beat):
                task.cancel()
            await asyncio.gather(work, beat, return_exceptions=True)
            await asyncio.shield(self._finish(evaluation_id, ended))

    async def _beat(self, evaluation_id: uuid.UUID) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                async with self._sessionmaker() as session:
                    alive = await session.scalar(
                        update(Evaluation)
                        .where(
                            Evaluation.id == evaluation_id,
                            Evaluation.status == EvaluationStatus.running,
                        )
                        .values(heartbeat_at=datetime.now(UTC))
                        .returning(Evaluation.id)
                    )
                    await session.commit()
            except Exception:
                logger.exception("evaluation heartbeat failed")
                continue
            if alive is None:
                return

    async def _finish(self, evaluation_id: uuid.UUID, status: EvaluationStatus) -> None:
        try:
            async with self._sessionmaker() as session:
                # Someone who stopped it has already written the status.
                await session.execute(
                    update(Evaluation)
                    .where(
                        Evaluation.id == evaluation_id,
                        Evaluation.status == EvaluationStatus.running,
                    )
                    .values(status=status, finished_at=datetime.now(UTC))
                )
                await session.commit()
        except Exception:
            # Its heartbeat goes stale instead, which reads as interrupted.
            logger.exception("evaluation could not be finished")

    async def _work(
        self, evaluation_id: uuid.UUID, workspace_id: uuid.UUID, config: HarnessConfig
    ) -> None:
        async with self._sessionmaker() as session:
            ids = list(
                await session.scalars(
                    select(EvaluationResult.id)
                    .where(EvaluationResult.evaluation_id == evaluation_id)
                    .order_by(EvaluationResult.position)
                )
            )
        for result_id in ids:
            async with self._sessionmaker() as session:
                row = await session.get(EvaluationResult, result_id)
            if row is None:
                return  # The harness was deleted meanwhile.
            case = CaseContent(name=row.case_name, **row.case_content)
            out, given = await self._run_case(workspace_id, config, case)
            if out.state == RunState.cancelled:
                raise asyncio.CancelledError
            judgements = {}
            if out.state == RunState.completed and out.output is not None:
                data = {**given, "response": out.output}
                for criterion in case.criteria():
                    judgements[criterion] = await self._assess(
                        workspace_id, config, criterion, data
                    )
            await self._store(result_id, case, out, judgements)

    async def _run_case(
        self, workspace_id: uuid.UUID, config: HarnessConfig, case: CaseContent
    ) -> tuple[Outcome, JsonObject]:
        """How the case went, and what the harness was given, after its policies."""
        try:
            history = [Turn(role=t.role, text=t.text) for t in case.history]
            screened = await asyncio.to_thread(screen, config, case.values, history)
            prepared = prepare(config, screened.values, screened.history)
            bindings, reason = candidates(
                config,
                screened.values,
                prepared.estimated_tokens,
                paces=self._runner.speeds.paces(workspace_id, config),
            )
        except Invalid as refused:
            message = refused.message
            if isinstance(refused.details, dict):
                message += "".join(f" {name}: {why}" for name, why in refused.details.items())
            failed = Outcome(state=RunState.failed, error_code=refused.code, error_message=message)
            return failed, {}
        engine = self._engine(workspace_id, config)
        given = dict(prepared.request)
        if prepared.added is not None:
            given["added_context"] = prepared.added
        try:
            return await engine.run(prepared, bindings, reason, screened.decisions), given
        except Exception:
            logger.exception("evaluation case failed unexpectedly")
            out = engine.outcome
            out.state, out.output = RunState.failed, None
            out.error_code, out.error_message = "internal_error", "Something failed on the server."
            return out, given

    async def _assess(
        self, workspace_id: uuid.UUID, config: HarnessConfig, criterion: str, data: JsonObject
    ) -> Judgement:
        engine = self._engine(workspace_id, config)
        try:
            judgement = await engine.assess(criterion, data)
        except Exception:
            logger.exception("scoring failed unexpectedly")
            return engine.assessment(None, "Something failed on the server.")
        reason = judgement.reason and storable(judgement.reason[:REASON_CHARACTERS])
        return judgement.model_copy(update={"reason": reason})

    def _engine(self, workspace_id: uuid.UUID, config: HarnessConfig) -> Engine:
        # Without circuits. A case has to show what the harness does by itself, not that the cases
        # before it failed, and one case at a time does not crowd a provider that is unwell.
        return Engine(
            config,
            self._runner.providers_for(workspace_id),
            lambda _: None,
            toolbox=self._runner.toolbox(workspace_id, config),
            approve=nobody_to_ask,
            escalate=nobody_to_review,
            timed=self._runner.speeds.timer(workspace_id, config),
        )

    async def _store(
        self,
        result_id: uuid.UUID,
        case: CaseContent,
        out: Outcome,
        judgements: Mapping[str, Judgement],
    ) -> None:
        checks = judge(
            case,
            Observed(
                completed=out.state == RunState.completed,
                output=out.output,
                error_code=out.error_code,
                error_message=out.error_message,
                model=out.model,
                tools_used=frozenset(
                    s.tool
                    for s in out.steps
                    if isinstance(s, ToolEvent) and s.status == "done" and s.tool
                ),
                duration_ms=out.duration_ms,
            ),
            judgements,
        )
        passed = all(c.passed for c in checks)
        async with self._sessionmaker() as session:
            await session.execute(
                update(EvaluationResult)
                .where(EvaluationResult.id == result_id)
                .values(
                    status=ResultStatus.passed if passed else ResultStatus.failed,
                    checks=[storable_fields(c.model_dump(mode="json")) for c in checks],
                    output=None if out.output is None else storable(out.output),
                    model=out.model,
                    input_tokens=out.input_tokens,
                    output_tokens=out.output_tokens,
                    cost_usd=out.cost_usd,
                    duration_ms=out.duration_ms,
                    steps=[storable_fields(s.model_dump(mode="json")) for s in out.steps],
                )
            )
            await session.commit()
