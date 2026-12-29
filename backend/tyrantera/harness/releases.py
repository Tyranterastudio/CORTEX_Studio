"""Which revision serves each stage, how it got there, and what stops another from taking over.

The history is append-only, and its latest entry for a stage is what the stage runs. Every change
holds the harness's row, so changes happen one after the other.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.core.config import Settings
from tyrantera.core.errors import Conflict, Forbidden, Invalid, NotFound
from tyrantera.harness import service
from tyrantera.harness.credentials import require_credentials
from tyrantera.harness.domain.config import HarnessConfig, load_config
from tyrantera.harness.domain.evaluation import BarResult
from tyrantera.harness.domain.validation import Severity, validate
from tyrantera.harness.evaluation_report import SetChanges, measure, scores_of, set_changes
from tyrantera.harness.models import CaseSet, Evaluation, Harness, Release
from tyrantera.harness.runtime.evaluator import EvaluationStatus
from tyrantera.harness.runtime.prepare import run_blockers
from tyrantera.identity.access import Access, Permission


class ReleaseStage(StrEnum):
    staging = "staging"
    production = "production"


class ReleaseKind(StrEnum):
    promoted = "promoted"
    rolled_back = "rolled_back"
    withdrawn = "withdrawn"


class Evidence(BaseModel):
    """What the latest evaluation of a revision on one test set showed."""

    evaluation_id: uuid.UUID
    set_name: str
    passed: int
    total: int
    baseline_id: uuid.UUID | None = Field(
        description="The evaluation of the revision in production that this was compared with."
    )
    bars: list[BarResult]
    set_since: SetChanges | None = Field(
        default=None,
        description="How the test set differed from what the evaluation ran. It holds nothing "
        "back. Null in releases from before this was kept.",
    )


class Readiness(BaseModel):
    stage: ReleaseStage
    revision: int
    problems: list[str] = Field(description="Empty when the revision can take over the stage.")
    has_bars: bool = Field(description="Whether the revision sets any release bar.")
    evidence: list[Evidence]


def require_stage(access: Access, stage: ReleaseStage) -> None:
    """Refuse someone who may change staging but not production."""
    if stage == ReleaseStage.production and not access.can(Permission.release_production):
        raise Forbidden(
            f"The {access.role} role cannot change production.",
            details={"required_permission": Permission.release_production, "role": access.role},
        )


async def current(session: AsyncSession, harness: Harness, stage: ReleaseStage) -> Release | None:
    """The latest change to a stage. Its revision is None when the stage was emptied."""
    return await session.scalar(
        select(Release)
        .where(Release.harness_id == harness.id, Release.stage == stage)
        .order_by(Release.number.desc())
        .limit(1)
    )


async def serving(session: AsyncSession, harness: Harness, stage: ReleaseStage) -> int | None:
    placed = await current(session, harness, stage)
    return placed.revision if placed else None


async def _last_served(session: AsyncSession, harness: Harness) -> int | None:
    """What production ran last. Emptying it first is no way around a comparison."""
    return await session.scalar(
        select(Release.revision)
        .where(
            Release.harness_id == harness.id,
            Release.stage == ReleaseStage.production,
            Release.revision.is_not(None),
        )
        .order_by(Release.number.desc())
        .limit(1)
    )


# What stands in the way


async def _cannot_run(
    session: AsyncSession, harness: Harness, config: HarnessConfig, settings: Settings
) -> list[str]:
    errors = [i for i in validate(config) if i.severity == Severity.error]
    if found := errors or run_blockers(config):
        return [i.message for i in found]
    try:
        await require_credentials(session, harness.workspace_id, config, settings)
    except Invalid as refused:
        return [refused.message]
    return []


async def _latest_evaluations(
    session: AsyncSession, harness: Harness, revision: int
) -> list[Evaluation]:
    """The latest finished evaluation of a revision on each test set that still exists."""
    rows = await session.scalars(
        select(Evaluation)
        .ext(distinct_on(Evaluation.set_id))
        .join(CaseSet, CaseSet.id == Evaluation.set_id)
        .where(
            Evaluation.harness_id == harness.id,
            Evaluation.revision == revision,
            Evaluation.status == EvaluationStatus.completed,
        )
        .order_by(Evaluation.set_id, Evaluation.started_at.desc(), Evaluation.id)
    )
    return sorted(rows, key=lambda e: e.set_name)


async def _evidence(
    session: AsyncSession, harness: Harness, config: HarnessConfig, revision: int
) -> tuple[list[Evidence], list[str]]:
    """What the evaluations show, and which release bars that leaves in the way."""
    last = await _last_served(session, harness)
    against = None if last == revision else last
    earlier = await _latest_evaluations(session, harness, against) if against else []
    baselines = {e.set_id: e for e in earlier}
    evidence, problems = [], []
    for evaluation in await _latest_evaluations(session, harness, revision):
        baseline = baselines.get(evaluation.set_id)
        measured = measure(
            config.evaluation,
            await scores_of(session, evaluation),
            await scores_of(session, baseline) if baseline else None,
        )
        evidence.append(
            Evidence(
                evaluation_id=evaluation.id,
                set_name=evaluation.set_name,
                passed=measured.summary.passed,
                total=measured.summary.total,
                baseline_id=baseline.id if baseline else None,
                bars=measured.bars,
                set_since=await set_changes(session, evaluation),
            )
        )
        if any(b.met is False for b in measured.bars):
            problems.append(f"It misses a release bar on “{evaluation.set_name}”.")
        # The first revision to reach production has nothing it could have made worse.
        elif against and any(b.met is None for b in measured.bars):
            problems.append(
                f"Regressions on “{evaluation.set_name}” are not known. Evaluate revision "
                f"{against}, the last one in production, on the same test cases."
            )
    return evidence, problems


async def readiness(
    session: AsyncSession, harness: Harness, stage: ReleaseStage, revision: int, settings: Settings
) -> Readiness:
    row = await service.get_revision(session, harness, revision)
    config = load_config(row.config)
    problems = await _cannot_run(session, harness, config, settings)
    bars = config.evaluation
    has_bars = any(
        b is not None for b in (bars.min_pass_rate, bars.max_regressions, bars.max_p95_latency_ms)
    )
    evidence: list[Evidence] = []
    if stage == ReleaseStage.production:
        if await serving(session, harness, ReleaseStage.staging) != revision:
            problems.append(f"Revision {revision} is not in staging. Put it there first.")
        evidence, missed = await _evidence(session, harness, config, revision)
        problems += missed
        if has_bars and not evidence:
            problems.append(f"Revision {revision} sets release bars but has not been evaluated.")
    return Readiness(
        stage=stage, revision=revision, problems=problems, has_bars=has_bars, evidence=evidence
    )


# Changing a stage


async def _open(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    stage: ReleaseStage,
    replaces: int | None,
) -> Harness:
    """The harness, held until the transaction ends. `replaces` is what the caller saw there."""
    harness = await service.get_for_update(session, access, harness_id)
    now = await serving(session, harness, stage)
    if now != replaces:
        holds = f"revision {now}" if now else "nothing"
        raise Conflict(
            f"The {stage} stage has changed since you looked. It now runs {holds}.",
            code="stage_changed",
            details={"revision": now},
        )
    return harness


async def _add(
    session: AsyncSession,
    access: Access,
    harness: Harness,
    stage: ReleaseStage,
    kind: ReleaseKind,
    revision: int | None,
    note: str,
    evidence: Sequence[Evidence] = (),
) -> Release:
    last = await session.scalar(
        select(Release.number)
        .where(Release.harness_id == harness.id)
        .order_by(Release.number.desc())
        .limit(1)
    )
    before = await serving(session, harness, stage)
    release = Release(
        id=uuid.uuid4(),
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        number=(last or 0) + 1,
        stage=stage,
        kind=kind,
        revision=revision,
        replaced=before,
        note=note,
        evidence=[e.model_dump(mode="json") for e in evidence],
        user_id=access.user.id,
        created_at=datetime.now(UTC),
    )
    session.add(release)
    service.record(
        session,
        access,
        harness,
        f"release.{kind}",
        stage=stage.value,
        revision=revision,
        replaced=before,
    )
    return release


async def promote(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    stage: ReleaseStage,
    revision: int,
    *,
    replaces: int | None,
    note: str,
    settings: Settings,
) -> Release:
    harness = await _open(session, access, harness_id, stage, replaces)
    if revision == replaces:
        raise Conflict(f"Revision {revision} is already in {stage}.", code="already_there")
    ready = await readiness(session, harness, stage, revision, settings)
    if ready.problems:
        raise Conflict(ready.problems[0], code="not_ready", details=ready.problems)
    return await _add(
        session, access, harness, stage, ReleaseKind.promoted, revision, note, ready.evidence
    )


async def roll_back(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    revision: int,
    *,
    replaces: int | None,
    note: str,
    settings: Settings,
) -> Release:
    """Put a revision back that production has run before. It passed its bars then."""
    harness = await _open(session, access, harness_id, ReleaseStage.production, replaces)
    if revision == replaces:
        raise Conflict(f"Revision {revision} is already in production.", code="already_there")
    ran = await session.scalar(
        select(Release.id)
        .where(
            Release.harness_id == harness.id,
            Release.stage == ReleaseStage.production,
            Release.revision == revision,
        )
        .limit(1)
    )
    if ran is None:
        raise Conflict(
            f"Revision {revision} has never been in production, so there is nothing to go back to.",
            code="never_released",
        )
    config = load_config((await service.get_revision(session, harness, revision)).config)
    if problems := await _cannot_run(session, harness, config, settings):
        raise Conflict(problems[0], code="not_ready", details=problems)
    return await _add(
        session, access, harness, ReleaseStage.production, ReleaseKind.rolled_back, revision, note
    )


async def withdraw(
    session: AsyncSession,
    access: Access,
    harness_id: uuid.UUID,
    stage: ReleaseStage,
    *,
    replaces: int | None,
    note: str,
) -> Release:
    """Empty a stage, so that nothing runs there."""
    harness = await _open(session, access, harness_id, stage, replaces)
    if replaces is None:
        raise Conflict(f"Nothing is in {stage}.", code="stage_empty")
    return await _add(session, access, harness, stage, ReleaseKind.withdrawn, None, note)


async def refuse_while_live(session: AsyncSession, harness: Harness) -> None:
    if live := await serving(session, harness, ReleaseStage.production):
        raise Conflict(
            f"Revision {live} is in production. Take it out under Releases first.",
            code="in_production",
        )


async def revision_in(session: AsyncSession, harness: Harness, stage: ReleaseStage) -> int:
    revision = await serving(session, harness, stage)
    if revision is None:
        raise NotFound(f"Nothing is in {stage}.")
    return revision
