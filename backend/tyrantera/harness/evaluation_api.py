import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case as sql_case
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.config import SettingsDep
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.harness import service
from tyrantera.harness.credentials import require_credentials
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding, load_config
from tyrantera.harness.domain.evaluation import (
    BarResult,
    CaseChange,
    CaseContent,
    CheckResult,
    Recommendation,
    ResultStatus,
    Scored,
    Summary,
    against_bars,
    changes,
    recommend,
    summarise,
)
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.models import Evaluation, EvaluationCase, EvaluationResult, Harness
from tyrantera.harness.runtime.engine import Step
from tyrantera.harness.runtime.evaluator import (
    STALE_AFTER,
    EvaluationStatus,
    Evaluator,
    current_status,
)
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(
    prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}", tags=["evaluations"]
)

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanWrite = Annotated[Access, Depends(require(Permission.evaluation_write))]
CanRun = Annotated[Access, Depends(require(Permission.harness_run))]

MAX_CASES = 200


class CaseOut(CaseContent):
    id: uuid.UUID
    created_at: datetime

    @classmethod
    def build(cls, row: EvaluationCase) -> "CaseOut":
        return cls(id=row.id, created_at=row.created_at, name=row.name, **row.content)


class CasesIn(BaseModel):
    cases: Annotated[list[CaseContent], Field(min_length=1, max_length=MAX_CASES)]


class EvaluationIn(BaseModel):
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = Field(
        default=None, description="Null evaluates the latest."
    )


class EvaluationSummary(BaseModel):
    id: uuid.UUID
    revision: int
    status: EvaluationStatus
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
    status: EvaluationStatus
    started_at: datetime
    finished_at: datetime | None
    summary: Summary
    bars: list[BarResult]
    recommendation: Recommendation
    comparison: Comparison | None
    results: list[ResultOut]


async def _open_harness(session: AsyncSession, access: Access, harness_id: uuid.UUID) -> Harness:
    harness = await service.get(session, access, harness_id)
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to make changes.", code="archived")
    return harness


def _audit(
    session: AsyncSession, access: Access, harness: Harness, action: str, **details: object
) -> None:
    audit.record(
        session,
        workspace_id=access.workspace.id,
        actor_id=access.user.id,
        action=action,
        target_type="harness",
        target_id=harness.id,
        target_label=harness.name,
        **details,
    )


async def _refuse_sensitive(
    session: AsyncSession, harness: Harness, cases: list[CaseContent]
) -> None:
    """Test cases are stored readable, so they never hold what a harness marks as sensitive."""
    revision = await service.get_revision(session, harness, harness.head_revision)
    variables = load_config(revision.config).instructions.variables
    sensitive = {v.name for v in variables if v.sensitive}
    if held := sorted({name for c in cases for name in c.values if name in sensitive}):
        raise Invalid(
            f"“{held[0]}” is sensitive, so a test case cannot store a value for it.",
            code="sensitive_value",
            details=held,
        )


# Test cases


@router.get("/cases")
async def list_cases(harness_id: uuid.UUID, access: CanRead, session: SessionDep) -> list[CaseOut]:
    harness = await service.get(session, access, harness_id)
    return [CaseOut.build(row) for row in await _cases(session, harness)]


async def _cases(session: AsyncSession, harness: Harness) -> list[EvaluationCase]:
    rows = await session.scalars(
        select(EvaluationCase)
        .where(EvaluationCase.harness_id == harness.id)
        .order_by(EvaluationCase.created_at, EvaluationCase.id)
    )
    return list(rows)


@router.post("/cases", status_code=201)
async def add_cases(
    harness_id: uuid.UUID, body: CasesIn, access: CanWrite, session: SessionDep
) -> list[CaseOut]:
    """Add one or more test cases. Either all are added or none."""
    harness = await _open_harness(session, access, harness_id)
    # Taking the harness's row makes two people adding at once take turns at the limit.
    await session.execute(select(Harness.id).where(Harness.id == harness.id).with_for_update())
    held = await session.scalar(select(func.count()).where(EvaluationCase.harness_id == harness.id))
    if (held or 0) + len(body.cases) > MAX_CASES:
        raise Conflict(f"A harness can have {MAX_CASES} test cases.", code="too_many_cases")
    await _refuse_sensitive(session, harness, body.cases)
    now = datetime.now(UTC)
    rows = [
        EvaluationCase(
            id=uuid.uuid4(),
            workspace_id=harness.workspace_id,
            harness_id=harness.id,
            name=c.name,
            content=c.content(),
            created_by=access.user.id,
            # Spaced out to keep the order they came in.
            created_at=now + timedelta(microseconds=index),
        )
        for index, c in enumerate(body.cases)
    ]
    session.add_all(rows)
    _audit(session, access, harness, "test_cases.added", count=len(rows))
    await session.commit()
    return [CaseOut.build(row) for row in rows]


async def _case(session: AsyncSession, harness: Harness, case_id: uuid.UUID) -> EvaluationCase:
    row = await session.scalar(
        select(EvaluationCase).where(
            EvaluationCase.id == case_id, EvaluationCase.harness_id == harness.id
        )
    )
    if row is None:
        raise NotFound("Test case not found.")
    return row


@router.put("/cases/{case_id}")
async def update_case(
    harness_id: uuid.UUID,
    case_id: uuid.UUID,
    body: CaseContent,
    access: CanWrite,
    session: SessionDep,
) -> CaseOut:
    harness = await _open_harness(session, access, harness_id)
    row = await _case(session, harness, case_id)
    await _refuse_sensitive(session, harness, [body])
    row.name, row.content = body.name, body.content()
    _audit(session, access, harness, "test_cases.changed", case=str(case_id))
    await session.commit()
    return CaseOut.build(row)


@router.delete("/cases/{case_id}", status_code=204)
async def delete_case(
    harness_id: uuid.UUID, case_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> None:
    """Remove a test case. Evaluations that used it keep their copy."""
    harness = await _open_harness(session, access, harness_id)
    row = await _case(session, harness, case_id)
    await session.execute(delete(EvaluationCase).where(EvaluationCase.id == row.id))
    _audit(session, access, harness, "test_cases.removed", case=str(case_id))
    await session.commit()


# Evaluations


@router.post("/evaluations", status_code=202)
async def start_evaluation(
    harness_id: uuid.UUID,
    body: EvaluationIn,
    access: CanRun,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> EvaluationSummary:
    """Run a saved revision against every test case, in the background.

    Tools that need no approval are really called. Calls that need one are declined.
    """
    harness = await _open_harness(session, access, harness_id)
    revision = await service.get_revision(session, harness, body.revision or harness.head_revision)
    config = load_config(revision.config)
    errors = [i for i in validate(config) if i.severity == Severity.error]
    cases = await _cases(session, harness)
    scoring = _scoring(config, cases)
    chosen = scoring.id if scoring else None
    if blocked := errors or run_blockers(config, scoring=chosen):
        raise Invalid(blocked[0].message, code="not_runnable", details=blocked)
    await require_credentials(session, harness.workspace_id, config, settings, scoring=chosen)
    if not cases:
        raise Conflict("Add a test case first.", code="no_cases")

    now = datetime.now(UTC)
    # A process that died left its evaluation marked as running, which would block this one.
    await session.execute(
        update(Evaluation)
        .where(
            Evaluation.workspace_id == harness.workspace_id,
            Evaluation.status == EvaluationStatus.running,
            Evaluation.heartbeat_at < now - STALE_AFTER,
        )
        .values(status=EvaluationStatus.interrupted, finished_at=Evaluation.heartbeat_at)
    )
    await _forget_old_responses(session, harness, config, now)
    evaluation = Evaluation(
        id=uuid.uuid4(),
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        revision=revision.number,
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
            case_content=row.content,
            case_hash=_case_hash(row, scoring),
            status=ResultStatus.pending,
            checks=[],
            steps=[],
        )
        for position, row in enumerate(cases)
    )
    _audit(session, access, harness, "evaluation.started", revision=revision.number)
    await session.commit()
    evaluator: Evaluator = request.app.state.evaluator
    evaluator.start(evaluation.id, harness.workspace_id, config)
    return EvaluationSummary(
        id=evaluation.id,
        revision=evaluation.revision,
        status=EvaluationStatus.running,
        total=len(cases),
        passed=0,
        failed=0,
        started_at=now,
        finished_at=None,
    )


def _judged(row: EvaluationCase) -> bool:
    return bool(CaseContent(name=row.name, **row.content).criteria())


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

    rows = await session.execute(
        select(
            Evaluation,
            func.count(EvaluationResult.id),
            count(ResultStatus.passed),
            count(ResultStatus.failed),
        )
        .join(EvaluationResult, EvaluationResult.evaluation_id == Evaluation.id)
        .where(Evaluation.harness_id == harness.id)
        .group_by(Evaluation.id)
        .order_by(Evaluation.started_at.desc(), Evaluation.id)
        .limit(limit)
    )
    return [_summary(e, total, passed, failed) for e, total, passed, failed in rows]


def _summary(evaluation: Evaluation, total: int, passed: int, failed: int) -> EvaluationSummary:
    return EvaluationSummary(
        id=evaluation.id,
        revision=evaluation.revision,
        status=current_status(evaluation),
        total=total,
        passed=passed,
        failed=failed,
        started_at=evaluation.started_at,
        finished_at=evaluation.finished_at,
    )


async def _evaluation(
    session: AsyncSession, harness: Harness, evaluation_id: uuid.UUID
) -> Evaluation:
    row = await session.scalar(
        select(Evaluation).where(
            Evaluation.id == evaluation_id, Evaluation.harness_id == harness.id
        )
    )
    if row is None:
        raise NotFound("Evaluation not found.")
    return row


async def _results(session: AsyncSession, evaluation: Evaluation) -> list[EvaluationResult]:
    rows = await session.scalars(
        select(EvaluationResult)
        .where(EvaluationResult.evaluation_id == evaluation.id)
        .order_by(EvaluationResult.position)
    )
    return list(rows)


def _scored(rows: list[EvaluationResult]) -> list[Scored]:
    return [
        Scored(
            case_key=str(r.case_id),
            case_hash=r.case_hash,
            status=ResultStatus(r.status),
            duration_ms=r.duration_ms,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            cost_usd=r.cost_usd,
        )
        for r in rows
    ]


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
    evaluation = await _evaluation(session, harness, evaluation_id)
    rows = await _results(session, evaluation)
    scored = _scored(rows)
    summary = summarise(scored)

    comparison, moved = None, None
    if baseline is not None:
        before = await _evaluation(session, harness, baseline)
        earlier = _scored(await _results(session, before))
        moved = changes(scored, earlier)
        counts = list(moved.values())
        then = summarise(earlier)
        comparison = Comparison(
            baseline=_summary(before, then.total, then.passed, then.failed),
            summary=then,
            regressed=counts.count(CaseChange.regressed),
            improved=counts.count(CaseChange.improved),
            not_comparable=counts.count(CaseChange.not_comparable),
        )
    revision = await service.get_revision(session, harness, evaluation.revision)
    # Without one case both sides ran, "no regressions" would say nothing.
    compared = comparison is not None and comparison.not_comparable < len(rows)
    bars = against_bars(
        load_config(revision.config).evaluation,
        summary,
        comparison.regressed if comparison and compared else None,
    )
    status = current_status(evaluation)
    return EvaluationOut(
        id=evaluation.id,
        revision=evaluation.revision,
        status=status,
        started_at=evaluation.started_at,
        finished_at=evaluation.finished_at,
        summary=summary,
        bars=bars,
        recommendation=recommend(bars, finished=status == EvaluationStatus.completed),
        comparison=comparison,
        results=[
            ResultOut.model_validate(
                {
                    "case": CaseContent(name=row.case_name, **row.case_content),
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
    evaluation = await _evaluation(session, harness, evaluation_id)
    stopped = await session.scalar(
        update(Evaluation)
        .where(Evaluation.id == evaluation.id, Evaluation.status == EvaluationStatus.running)
        .values(status=EvaluationStatus.cancelled, finished_at=datetime.now(UTC))
        .returning(Evaluation.id)
    )
    if stopped is None:
        raise Conflict("This evaluation has already ended.", code="evaluation_ended")
    _audit(session, access, harness, "evaluation.cancelled", revision=evaluation.revision)
    await session.commit()
    evaluator: Evaluator = request.app.state.evaluator
    evaluator.cancel(evaluation.id)
