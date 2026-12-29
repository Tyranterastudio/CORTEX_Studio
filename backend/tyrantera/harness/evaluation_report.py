"""What a stored evaluation measured, on its own and against another one."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select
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
from tyrantera.harness.models import CaseSet, Evaluation, EvaluationCase, EvaluationResult, Harness


class SetChanges(BaseModel):
    """How a test set differs from what an evaluation ran. Renaming or tagging is no change."""

    added: int = Field(description="Cases that were not in the evaluation.")
    changed: int = Field(description="Cases that ask or expect something else now.")
    removed: int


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


async def set_changes(session: AsyncSession, evaluation: Evaluation) -> SetChanges | None:
    """What happened to the test set since. None when the set is gone.

    The evaluation holds a copy of each case, so this compares contents and needs no history. A case
    that was changed and changed back is the same.
    """
    if await session.get(CaseSet, evaluation.set_id) is None:
        return None
    ran = (
        select(EvaluationResult.case_id, EvaluationResult.case_content)
        .where(EvaluationResult.evaluation_id == evaluation.id)
        .subquery()
    )
    now = (
        select(EvaluationCase.id, EvaluationCase.content)
        .where(EvaluationCase.set_id == evaluation.set_id)
        .subquery()
    )
    found = (
        await session.execute(
            select(
                func.count().filter(ran.c.case_id.is_(None)).label("added"),
                func.count().filter(ran.c.case_content != now.c.content).label("changed"),
                func.count().filter(now.c.id.is_(None)).label("removed"),
            ).select_from(ran.join(now, now.c.id == ran.c.case_id, full=True))
        )
    ).one()
    return SetChanges(added=found.added, changed=found.changed, removed=found.removed)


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
