"""Runs a harness against its test cases in the background, one case at a time.

The database holds the state, so a page can be closed, any server process can stop an evaluation,
and another one goes on with it when its process is gone.
"""

import asyncio
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.db import storable, storable_fields
from tyrantera.core.errors import Invalid
from tyrantera.core.queue import Lease, LeaseLost, Queue, exhausted
from tyrantera.harness.domain.config import HarnessConfig, JsonObject, load_config
from tyrantera.harness.domain.evaluation import (
    CaseContent,
    Judgement,
    Observed,
    ResultStatus,
    judge,
)
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.models import Evaluation, EvaluationResult, HarnessRevision
from tyrantera.harness.runtime.engine import Engine, Outcome, RunState
from tyrantera.harness.runtime.guardrails import screen
from tyrantera.harness.runtime.prepare import Turn, candidates, prepare, run_blockers
from tyrantera.harness.runtime.runner import Runner, nobody_to_ask, nobody_to_review
from tyrantera.harness.runtime.toolbox import ToolEvent

logger = logging.getLogger(__name__)

REASON_CHARACTERS = 2_000


class EvaluationStatus(StrEnum):
    running = "running"
    completed = "completed"
    cancelled = "cancelled"
    interrupted = "interrupted"


class Evaluator:
    """Does what is in `queue`, which has to be running for that."""

    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], runner: Runner, places: int
    ) -> None:
        self._sessionmaker = sessionmaker
        self._runner = runner
        self.queue = Queue(
            sessionmaker,
            Evaluation,
            unfinished=Evaluation.status == EvaluationStatus.running,
            order=Evaluation.started_at.asc(),
            do=self._evaluate,
            places=places,
        )

    async def _evaluate(self, work: Evaluation, lease: Lease) -> None:
        """Run the cases that have no result yet."""
        if why := exhausted(work):
            await self._end(lease, EvaluationStatus.interrupted, why)
            return
        async with self._sessionmaker() as session:
            stored = await session.scalar(
                select(HarnessRevision.config).where(
                    HarnessRevision.harness_id == work.harness_id,
                    HarnessRevision.number == work.revision,
                )
            )
            pending = list(
                await session.scalars(
                    select(EvaluationResult.id)
                    .where(
                        EvaluationResult.evaluation_id == work.id,
                        EvaluationResult.status == ResultStatus.pending,
                    )
                    .order_by(EvaluationResult.position)
                )
            )
        if stored is None:
            return  # The harness was deleted meanwhile, and the evaluation with it.
        # It could be run when it was started, maybe by another version of the server.
        unusable = f"This version of the server cannot run revision {work.revision}."
        try:
            config = load_config(stored)
        except ValueError:
            logger.error("evaluation has a configuration that cannot be read")
            await self._end(lease, EvaluationStatus.interrupted, unusable)
            return
        errors = [i for i in validate(config) if i.severity == Severity.error]
        for result_id in pending:
            async with self._sessionmaker() as session:
                row = await session.get(EvaluationResult, result_id)
            if row is None:
                return
            case = CaseContent(name=row.case_name, **row.case_content)
            scoring = config.evaluation.judge if case.criteria() else None
            if blocked := errors or run_blockers(config, scoring=scoring):
                why = f"{unusable} {blocked[0].message}"
                await self._end(lease, EvaluationStatus.interrupted, why)
                return
            out, given = await self._run_case(work.workspace_id, config, case, lease)
            if out.state == RunState.cancelled:
                raise asyncio.CancelledError
            judgements = {}
            if out.state == RunState.completed and out.output is not None:
                data = {**given, "response": out.output}
                for criterion in case.criteria():
                    judgements[criterion] = await self._assess(
                        work.workspace_id, config, criterion, data, lease
                    )
            await self._store(result_id, case, out, judgements, lease)
        await self._end(lease, EvaluationStatus.completed)

    async def _end(self, lease: Lease, status: EvaluationStatus, note: str | None = None) -> None:
        async with self._sessionmaker() as session:
            ended = await session.scalar(
                update(Evaluation)
                .where(lease.mine)
                .values(status=status, note=note, finished_at=datetime.now(UTC))
                .returning(Evaluation.id)
            )
            await session.commit()
        if ended is None:
            raise LeaseLost

    async def _run_case(
        self, workspace_id: uuid.UUID, config: HarnessConfig, case: CaseContent, lease: Lease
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
        engine = self._engine(workspace_id, config, lease)
        given = dict(prepared.request)
        if prepared.added is not None:
            given["added_context"] = prepared.added
        try:
            return await engine.run(prepared, bindings, reason, screened.decisions), given
        except LeaseLost:
            raise
        except Exception:
            logger.exception("evaluation case failed unexpectedly")
            out = engine.outcome
            out.state, out.output = RunState.failed, None
            out.error_code, out.error_message = "internal_error", "Something failed on the server."
            return out, given

    async def _assess(
        self,
        workspace_id: uuid.UUID,
        config: HarnessConfig,
        criterion: str,
        data: JsonObject,
        lease: Lease,
    ) -> Judgement:
        engine = self._engine(workspace_id, config, lease)
        try:
            judgement = await engine.assess(criterion, data)
        except Exception:
            logger.exception("scoring failed unexpectedly")
            return engine.assessment(None, "Something failed on the server.")
        reason = judgement.reason and storable(judgement.reason[:REASON_CHARACTERS])
        return judgement.model_copy(update={"reason": reason})

    def _engine(self, workspace_id: uuid.UUID, config: HarnessConfig, lease: Lease) -> Engine:
        # Without circuits. A case has to show what the harness does by itself, not that the cases
        # before it failed, and one case at a time does not crowd a provider that is unwell.
        return Engine(
            config,
            self._runner.providers_for(workspace_id),
            lambda _: None,
            toolbox=self._runner.toolbox(workspace_id, config, lease.acting),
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
        lease: Lease,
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
            # This also locks the evaluation until the result is in, so nobody takes it in between.
            mine = await session.scalar(
                update(Evaluation)
                .where(lease.mine)
                .values(acted=False, attempts=1)
                .returning(Evaluation.id)
            )
            if mine is None:
                raise LeaseLost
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
