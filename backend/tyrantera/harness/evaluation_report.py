"""What a stored evaluation measured, on its own and against another one."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from tyrantera.core.errors import NotFound
from tyrantera.harness.domain.config import Evaluation as Bars
from tyrantera.harness.domain.evaluation import (
    BarResult,
    CaseChange,
    ResultStatus,
    Scored,
    Summary,
    against_bars,
    changes,
    summarise,
)
from tyrantera.harness.models import Evaluation, EvaluationResult, Harness


@dataclass(frozen=True)
class Compared:
    summary: Summary
    changes: Mapping[str, CaseChange]

    def count(self, change: CaseChange) -> int:
        return list(self.changes.values()).count(change)


@dataclass(frozen=True)
class Measured:
    summary: Summary
    bars: list[BarResult]
    compared: Compared | None


async def find_evaluation(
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


async def results_of(session: AsyncSession, evaluation: Evaluation) -> list[EvaluationResult]:
    return list(await session.scalars(_results(evaluation)))


async def scores_of(session: AsyncSession, evaluation: Evaluation) -> list[EvaluationResult]:
    """The results with only what `measure` reads, without the texts, which are most of it."""
    measured = load_only(
        EvaluationResult.case_id,
        EvaluationResult.case_hash,
        EvaluationResult.status,
        EvaluationResult.duration_ms,
        EvaluationResult.input_tokens,
        EvaluationResult.output_tokens,
        EvaluationResult.cost_usd,
        raiseload=True,
    )
    return list(await session.scalars(_results(evaluation).options(measured)))


def _results(evaluation: Evaluation) -> Select[EvaluationResult]:
    return (
        select(EvaluationResult)
        .where(EvaluationResult.evaluation_id == evaluation.id)
        .order_by(EvaluationResult.position)
    )


def measure(
    bars: Bars, rows: Sequence[EvaluationResult], before: Sequence[EvaluationResult] | None
) -> Measured:
    scored = _scored(rows)
    summary = summarise(scored)
    compared, regressions = None, None
    if before is not None:
        earlier = _scored(before)
        compared = Compared(summarise(earlier), changes(scored, earlier))
        # Without one case both sides ran, "no regressions" would say nothing.
        if compared.count(CaseChange.not_comparable) < len(rows):
            regressions = compared.count(CaseChange.regressed)
    return Measured(summary, against_bars(bars, summary, regressions), compared)


def _scored(rows: Sequence[EvaluationResult]) -> list[Scored]:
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
