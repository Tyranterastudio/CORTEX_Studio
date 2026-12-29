import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case as sql_case
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid
from tyrantera.core.queue import LOST_AFTER
from tyrantera.harness import service
from tyrantera.harness.case_api import cases_of, find_set, open_harness, record, stored
from tyrantera.harness.credentials import require_credentials
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding, load_config
from tyrantera.harness.domain.evaluation import (
    BarResult,
    CaseChange,
    CaseContent,
    CheckResult,
    Recommendation,
    ResultStatus,
    Summary,
    recommend,
)
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.evaluation_report import (
    SetChanges,
    find_evaluation,
    measure,
    results_of,
    scores_of,
    set_changes,
)
from tyrantera.harness.models import Evaluation, EvaluationCase, EvaluationResult, Harness
from tyrantera.harness.runtime.engine import Step
from tyrantera.harness.runtime.evaluator import (
    EvaluationStatus,
    Evaluator,
)
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(
    prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}", tags=["evaluations"]
)

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanRun = Annotated[Access, Depends(require(Permission.harness_run))]


class EvaluationIn(BaseModel):
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = Field(
        default=None, description="Null evaluates the latest."
    )
    set_id: uuid.UUID | None = Field(default=None, description="Null runs the oldest test set.")


class EvaluationSummary(BaseModel):
    id: uuid.UUID
    revision: int
    set_id: uuid.UUID
    set_name: str = Field(description="As it was called when the evaluation started.")
    status: EvaluationStatus
    waiting: bool = Field(
        description="No server is working on it now. The next one with room goes on with it."
    )
    total: int
    passed: int
    failed: int
    started_at: datetime
    finished_at: datetime | None


class ResultOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    case: CaseContent = Field(description="The case as it was when the evaluation started.")
    status: ResultStatus
    change: CaseChange | None = Field(description="Against the baseline, when one was given.")
    checks: list[CheckResult]
    output: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    duration_ms: int | None
    steps: list[Step]


class Comparison(BaseModel):
    baseline: EvaluationSummary
    summary: Summary
    regressed: int
    improved: int
    not_comparable: int = Field(description="Cases that are new, were edited or did not run.")


class EvaluationOut(BaseModel):
    id: uuid.UUID
    revision: int
    set_id: uuid.UUID
    set_name: str = Field(description="As it was called when the evaluation started.")
    status: EvaluationStatus
    waiting: bool = Field(
        description="No server is working on it now. The next one with room goes on with it."
    )
    started_at: datetime
    finished_at: datetime | None
    note: str | None = Field(description="Why it was interrupted, when that is known.")
    summary: Summary
    bars: list[BarResult]
    recommendation: Recommendation
    comparison: Comparison | None
    set_since: SetChanges | None = Field(
        description="How the test set differs now from what ran here. Null when the set is gone."
    )
    results: list[ResultOut]


@router.post("/evaluations", status_code=202)
async def start_evaluation(
    harness_id: uuid.UUID,
    body: EvaluationIn,
    access: CanRun,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> EvaluationSummary:
    """Run a saved revision against every case of a test set, in the background.

    Tools that need no approval are really called. Calls that need one are declined.

    It survives a restart of the server: results stay, and a server goes on with the cases that have
    none. The case that was under way is run again, unless a tool that can change something was
    called in it. Then the evaluation ends as interrupted, and `note` says why.
    """
    harness = await open_harness(session, access, harness_id)
    revision = await service.get_revision(session, harness, body.revision or harness.head_revision)
    config = load_config(revision.config)
    errors = [i for i in validate(config) if i.severity == Severity.error]
    chosen_set = await find_set(session, harness, body.set_id)
    cases = await cases_of(session, chosen_set) if chosen_set else []
    scoring = _scoring(config, cases)
    chosen = scoring.id if scoring else None
    if blocked := errors or run_blockers(config, scoring=chosen):
        raise Invalid(blocked[0].message, code="not_runnable", details=blocked)
    await require_credentials(session, harness.workspace_id, config, settings, scoring=chosen)
    if chosen_set is None or not cases:
        raise Conflict("Add a test case first.", code="no_cases")

    now = datetime.now(UTC)
    await _forget_old_responses(session, harness, config, now)
    evaluation = Evaluation(
        id=uuid.uuid4(),
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        revision=revision.number,
        set_id=chosen_set.id,
        set_name=chosen_set.name,
        user_id=access.user.id,
        status=EvaluationStatus.running,
        started_at=now,
        heartbeat_at=now,
    )
    session.add(evaluation)
    try:
        await session.flush()
    except IntegrityError as error:
        raise Conflict(
            "This workspace already has an evaluation running. Wait for it, or stop it.",
            code="evaluation_running",
        ) from error
    session.add_all(
        EvaluationResult(
            evaluation_id=evaluation.id,
            position=position,
            case_id=row.id,
            case_name=row.name,
            case_tags=row.tags,
            case_content=row.content,
            case_hash=_case_hash(row, scoring),
            status=ResultStatus.pending,
            checks=[],
            steps=[],
        )
        for position, row in enumerate(cases)
    )
    record(
        session,
        access,
        harness,
        "evaluation.started",
        revision=revision.number,
        set=chosen_set.name,
    )
    await session.commit()
    evaluator: Evaluator = request.app.state.evaluator
    evaluator.queue.added()
    return EvaluationSummary(
        id=evaluation.id,
        revision=evaluation.revision,
        set_id=evaluation.set_id,
        set_name=evaluation.set_name,
        status=EvaluationStatus.running,
        waiting=True,
        total=len(cases),
        passed=0,
        failed=0,
        started_at=now,
        finished_at=None,
    )


def _judged(row: EvaluationCase) -> bool:
    return bool(CaseContent.model_validate(stored(row)).criteria())


def _scoring(config: HarnessConfig, cases: list[EvaluationCase]) -> ModelBinding | None:
    """The model that judges answers, or None when no test case asks for that."""
    if not any(_judged(row) for row in cases):
        return None
    chosen = config.evaluation.judge
    if chosen is None:
        raise Invalid(
            "A test case asks a model to judge the answer. Choose that model in the Builder, under "
            "Evaluation, and save.",
            code="no_judge",
        )
    # None is a model that was removed, which validation reports.
    return next((b for b in config.models.bindings if b.id == chosen), None)


def _case_hash(row: EvaluationCase, scoring: ModelBinding | None) -> str:
    """What was asked. Another judge, or the same with other settings, asks something else."""
    if scoring is None or not _judged(row):
        return service.content_hash(row.content)
    judge = scoring.model_dump(mode="json", exclude={"id", "credential"})
    return service.content_hash({"case": row.content, "judge": judge})


# A judge's reasons can quote the response, so they go with it.
_WITHOUT_REASONS = text("""(
    SELECT coalesce(jsonb_agg(
        CASE WHEN jsonb_typeof(item -> 'judgement') = 'object'
             THEN jsonb_set(item, '{judgement,reason}', 'null') ELSE item END
        ORDER BY place), '[]')
    FROM jsonb_array_elements(evaluation_results.checks) WITH ORDINALITY AS c(item, place)
)""")


async def _forget_old_responses(
    session: AsyncSession, harness: Harness, config: HarnessConfig, now: datetime
) -> None:
    """Verdicts stay as evidence. Responses go after the harness's retention time."""
    expired = now - timedelta(days=config.observability.retention_days)
    old = select(Evaluation.id).where(
        Evaluation.harness_id == harness.id, Evaluation.started_at < expired
    )
    await session.execute(
        update(EvaluationResult)
        .where(EvaluationResult.evaluation_id.in_(old), EvaluationResult.output.is_not(None))
        .values(output=None, checks=_WITHOUT_REASONS)
    )


@router.get("/evaluations")
async def list_evaluations(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[EvaluationSummary]:
    """The latest evaluations, newest first."""
    harness = await service.get(session, access, harness_id)

    def count(status: ResultStatus):  # type: ignore[no-untyped-def]
        return func.sum(sql_case((EvaluationResult.status == status, 1), else_=0))

    # Chosen first, so that only their results are counted and not those of every evaluation.
    latest = (
        select(Evaluation.id)
        .where(Evaluation.harness_id == harness.id)
        .order_by(Evaluation.started_at.desc(), Evaluation.id)
        .limit(limit)
    )
    rows = await session.execute(
        select(
            Evaluation,
            func.count(EvaluationResult.id),
            count(ResultStatus.passed),
            count(ResultStatus.failed),
        )
        .join(EvaluationResult, EvaluationResult.evaluation_id == Evaluation.id)
        .where(Evaluation.id.in_(latest))
        .group_by(Evaluation.id)
        .order_by(Evaluation.started_at.desc(), Evaluation.id)
    )
    return [_summary(e, total, passed, failed) for e, total, passed, failed in rows]


def _waiting(evaluation: Evaluation) -> bool:
    gone = evaluation.owner is None or evaluation.heartbeat_at < datetime.now(UTC) - LOST_AFTER
    return evaluation.status == EvaluationStatus.running and gone


def _summary(evaluation: Evaluation, total: int, passed: int, failed: int) -> EvaluationSummary:
    return EvaluationSummary(
        id=evaluation.id,
        revision=evaluation.revision,
        set_id=evaluation.set_id,
        set_name=evaluation.set_name,
        status=EvaluationStatus(evaluation.status),
        waiting=_waiting(evaluation),
        total=total,
        passed=passed,
        failed=failed,
        started_at=evaluation.started_at,
        finished_at=evaluation.finished_at,
    )


@router.get("/evaluations/{evaluation_id}")
async def get_evaluation(
    harness_id: uuid.UUID,
    evaluation_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    baseline: Annotated[
        uuid.UUID | None, Query(description="Another evaluation of this harness to compare with.")
    ] = None,
) -> EvaluationOut:
    harness = await service.get(session, access, harness_id)
    evaluation = await find_evaluation(session, harness, evaluation_id)
    rows = await results_of(session, evaluation)
    before = await find_evaluation(session, harness, baseline) if baseline else None
    revision = await service.get_revision(session, harness, evaluation.revision)
    measured = measure(
        load_config(revision.config).evaluation,
        rows,
        await scores_of(session, before) if before else None,
    )
    comparison, moved = None, None
    if before and (compared := measured.compared):
        moved, then = compared.changes, compared.summary
        comparison = Comparison(
            baseline=_summary(before, then.total, then.passed, then.failed),
            summary=then,
            regressed=compared.count(CaseChange.regressed),
            improved=compared.count(CaseChange.improved),
            not_comparable=compared.count(CaseChange.not_comparable),
        )
    status = EvaluationStatus(evaluation.status)
    return EvaluationOut(
        id=evaluation.id,
        revision=evaluation.revision,
        set_id=evaluation.set_id,
        set_name=evaluation.set_name,
        status=status,
        waiting=_waiting(evaluation),
        started_at=evaluation.started_at,
        finished_at=evaluation.finished_at,
        note=evaluation.note,
        summary=measured.summary,
        bars=measured.bars,
        recommendation=recommend(measured.bars, finished=status == EvaluationStatus.completed),
        comparison=comparison,
        set_since=await set_changes(session, evaluation),
        results=[
            ResultOut.model_validate(
                {
                    "case": CaseContent(name=row.case_name, tags=row.case_tags, **row.case_content),
                    "change": moved[str(row.case_id)] if moved else None,
                    **{
                        name: getattr(row, name)
                        for name in ResultOut.model_fields
                        if name not in ("case", "change")
                    },
                }
            )
            for row in rows
        ],
    )


@router.post("/evaluations/{evaluation_id}/cancel", status_code=204)
async def cancel_evaluation(
    harness_id: uuid.UUID,
    evaluation_id: uuid.UUID,
    access: CanRun,
    session: SessionDep,
    request: Request,
) -> None:
    """Stop an evaluation. The cases that already ran keep their results."""
    harness = await service.get(session, access, harness_id)
    evaluation = await find_evaluation(session, harness, evaluation_id)
    stopped = await session.scalar(
        update(Evaluation)
        .where(Evaluation.id == evaluation.id, Evaluation.status == EvaluationStatus.running)
        .values(status=EvaluationStatus.cancelled, finished_at=datetime.now(UTC))
        .returning(Evaluation.id)
    )
    if stopped is None:
        raise Conflict("This evaluation has already ended.", code="evaluation_ended")
    record(session, access, harness, "evaluation.cancelled", revision=evaluation.revision)
    await session.commit()
    evaluator: Evaluator = request.app.state.evaluator
    evaluator.queue.cancel(evaluation.id)
