"""Test sets and the test cases in them."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tyrantera.audit import service as audit
from tyrantera.core.db import SessionDep
from tyrantera.core.errors import Conflict, Invalid, NotFound
from tyrantera.harness import service
from tyrantera.harness.domain.config import load_config
from tyrantera.harness.domain.evaluation import CaseContent
from tyrantera.harness.models import CaseSet, EvaluationCase, Harness
from tyrantera.identity.access import Access, Permission, require

router = APIRouter(
    prefix="/v1/workspaces/{workspace_id}/harnesses/{harness_id}", tags=["evaluations"]
)

CanRead = Annotated[Access, Depends(require(Permission.harness_read))]
CanWrite = Annotated[Access, Depends(require(Permission.evaluation_write))]

MAX_SETS = 20
MAX_CASES = 200
FIRST_SET = "Main"

SetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class CaseSetIn(BaseModel):
    name: SetName
    copy_of: uuid.UUID | None = Field(
        default=None, description="Start with a copy of the cases in this set."
    )


class CaseSetChange(BaseModel):
    name: SetName


class CaseSetOut(BaseModel):
    id: uuid.UUID
    name: str
    cases: int
    created_at: datetime


class CaseOut(CaseContent):
    id: uuid.UUID
    set_id: uuid.UUID
    created_at: datetime

    @classmethod
    def build(cls, row: EvaluationCase) -> "CaseOut":
        return cls(id=row.id, set_id=row.set_id, created_at=row.created_at, **stored(row))


class CasesIn(BaseModel):
    set_id: uuid.UUID | None = Field(
        default=None,
        description=f"Null adds to the oldest set. If there is none yet, “{FIRST_SET}” is created.",
    )
    cases: Annotated[list[CaseContent], Field(min_length=1, max_length=MAX_CASES)]


def stored(row: EvaluationCase) -> dict[str, object]:
    """The fields of the `CaseContent` that a row holds."""
    return {**row.content, "name": row.name, "tags": row.tags}


async def open_harness(session: AsyncSession, access: Access, harness_id: uuid.UUID) -> Harness:
    harness = await service.get(session, access, harness_id)
    if harness.archived_at is not None:
        raise Conflict("This harness is archived. Restore it to make changes.", code="archived")
    return harness


def record(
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


async def find_set(
    session: AsyncSession, harness: Harness, set_id: uuid.UUID | None
) -> CaseSet | None:
    """The set with this id, or the oldest. None only when none was named and there is none."""
    query = select(CaseSet).where(CaseSet.harness_id == harness.id)
    if set_id is None:
        return await session.scalar(query.order_by(CaseSet.created_at, CaseSet.id).limit(1))
    found = await session.scalar(query.where(CaseSet.id == set_id))
    if found is None:
        raise NotFound("Test set not found.")
    return found


async def cases_of(session: AsyncSession, chosen: CaseSet) -> list[EvaluationCase]:
    rows = await session.scalars(
        select(EvaluationCase)
        .where(EvaluationCase.set_id == chosen.id)
        .order_by(EvaluationCase.created_at, EvaluationCase.id)
    )
    return list(rows)


async def _take_turns(session: AsyncSession, harness: Harness) -> None:
    """Hold the harness's row, so that two people cannot both slip under a limit."""
    await session.execute(select(Harness.id).where(Harness.id == harness.id).with_for_update())


async def _refuse_taken(
    session: AsyncSession, harness: Harness, name: str, but: uuid.UUID | None = None
) -> None:
    taken = await session.scalar(
        select(CaseSet.id).where(CaseSet.harness_id == harness.id, CaseSet.name == name)
    )
    if taken is not None and taken != but:
        raise Conflict(f"There is already a test set called “{name}”.", code="name_taken")


def _new_set(access: Access, harness: Harness, name: str) -> CaseSet:
    return CaseSet(
        id=uuid.uuid4(),
        workspace_id=harness.workspace_id,
        harness_id=harness.id,
        name=name,
        created_by=access.user.id,
        created_at=datetime.now(UTC),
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


def _new_cases(access: Access, chosen: CaseSet, cases: list[CaseContent]) -> list[EvaluationCase]:
    now = datetime.now(UTC)
    return [
        EvaluationCase(
            id=uuid.uuid4(),
            workspace_id=chosen.workspace_id,
            harness_id=chosen.harness_id,
            set_id=chosen.id,
            name=c.name,
            tags=c.tags,
            content=c.content(),
            created_by=access.user.id,
            # Spaced out to keep the order they came in.
            created_at=now + timedelta(microseconds=index),
        )
        for index, c in enumerate(cases)
    ]


# Test sets


@router.get("/test-sets")
async def list_test_sets(
    harness_id: uuid.UUID, access: CanRead, session: SessionDep
) -> list[CaseSetOut]:
    """Oldest first."""
    harness = await service.get(session, access, harness_id)
    rows = await session.execute(
        select(CaseSet, func.count(EvaluationCase.id))
        .outerjoin(EvaluationCase, EvaluationCase.set_id == CaseSet.id)
        .where(CaseSet.harness_id == harness.id)
        .group_by(CaseSet.id)
        .order_by(CaseSet.created_at, CaseSet.id)
    )
    return [_set_out(row, cases) for row, cases in rows]


def _set_out(row: CaseSet, cases: int) -> CaseSetOut:
    return CaseSetOut(id=row.id, name=row.name, cases=cases, created_at=row.created_at)


@router.post("/test-sets", status_code=201)
async def add_test_set(
    harness_id: uuid.UUID, body: CaseSetIn, access: CanWrite, session: SessionDep
) -> CaseSetOut:
    harness = await open_harness(session, access, harness_id)
    await _take_turns(session, harness)
    held = await session.scalar(select(func.count()).where(CaseSet.harness_id == harness.id))
    if (held or 0) >= MAX_SETS:
        raise Conflict(f"A harness can have {MAX_SETS} test sets.", code="too_many_sets")
    await _refuse_taken(session, harness, body.name)
    copied: list[CaseContent] = []
    if body.copy_of and (source := await find_set(session, harness, body.copy_of)):
        copied = [CaseContent.model_validate(stored(c)) for c in await cases_of(session, source)]
        await _refuse_sensitive(session, harness, copied)
    added = _new_set(access, harness, body.name)
    session.add(added)
    await session.flush()
    session.add_all(_new_cases(access, added, copied))
    record(session, access, harness, "test_set.added", set=body.name, cases=len(copied))
    await session.commit()
    return _set_out(added, len(copied))


@router.patch("/test-sets/{set_id}")
async def rename_test_set(
    harness_id: uuid.UUID,
    set_id: uuid.UUID,
    body: CaseSetChange,
    access: CanWrite,
    session: SessionDep,
) -> CaseSetOut:
    """Earlier evaluations keep the name the set had."""
    harness = await open_harness(session, access, harness_id)
    await _take_turns(session, harness)
    row = await _named_set(session, harness, set_id)
    await _refuse_taken(session, harness, body.name, but=row.id)
    record(session, access, harness, "test_set.renamed", before=row.name, after=body.name)
    row.name = body.name
    cases = await session.scalar(select(func.count()).where(EvaluationCase.set_id == row.id))
    await session.commit()
    return _set_out(row, cases or 0)


@router.delete("/test-sets/{set_id}", status_code=204)
async def delete_test_set(
    harness_id: uuid.UUID, set_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> None:
    """Remove a set and its cases. Evaluations that used them keep their copies."""
    harness = await open_harness(session, access, harness_id)
    row = await _named_set(session, harness, set_id)
    await session.execute(delete(CaseSet).where(CaseSet.id == row.id))
    record(session, access, harness, "test_set.removed", set=row.name)
    await session.commit()


async def _named_set(session: AsyncSession, harness: Harness, set_id: uuid.UUID) -> CaseSet:
    row = await find_set(session, harness, set_id)
    if row is None:
        raise NotFound("Test set not found.")
    return row


# Test cases


@router.get("/cases")
async def list_cases(
    harness_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    set_id: Annotated[uuid.UUID | None, Query(description="Null lists the oldest set.")] = None,
) -> list[CaseOut]:
    harness = await service.get(session, access, harness_id)
    chosen = await find_set(session, harness, set_id)
    return [CaseOut.build(row) for row in await cases_of(session, chosen)] if chosen else []


@router.post("/cases", status_code=201)
async def add_cases(
    harness_id: uuid.UUID, body: CasesIn, access: CanWrite, session: SessionDep
) -> list[CaseOut]:
    """Add one or more test cases. Either all are added or none."""
    harness = await open_harness(session, access, harness_id)
    await _take_turns(session, harness)
    chosen = await find_set(session, harness, body.set_id)
    if chosen is None:
        chosen = _new_set(access, harness, FIRST_SET)
        session.add(chosen)
        await session.flush()
    held = await session.scalar(select(func.count()).where(EvaluationCase.set_id == chosen.id))
    if (held or 0) + len(body.cases) > MAX_CASES:
        raise Conflict(f"A test set can have {MAX_CASES} cases.", code="too_many_cases")
    await _refuse_sensitive(session, harness, body.cases)
    rows = _new_cases(access, chosen, body.cases)
    session.add_all(rows)
    record(session, access, harness, "test_cases.added", count=len(rows), set=chosen.name)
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
    harness = await open_harness(session, access, harness_id)
    row = await _case(session, harness, case_id)
    await _refuse_sensitive(session, harness, [body])
    row.name, row.tags, row.content = body.name, body.tags, body.content()
    record(session, access, harness, "test_cases.changed", case=str(case_id))
    await session.commit()
    return CaseOut.build(row)


@router.delete("/cases/{case_id}", status_code=204)
async def delete_case(
    harness_id: uuid.UUID, case_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> None:
    """Remove a test case. Evaluations that used it keep their copy."""
    harness = await open_harness(session, access, harness_id)
    row = await _case(session, harness, case_id)
    await session.execute(delete(EvaluationCase).where(EvaluationCase.id == row.id))
    record(session, access, harness, "test_cases.removed", case=str(case_id))
    await session.commit()
