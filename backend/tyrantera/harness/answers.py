"""What an application gets about its run, whichever way it asks."""

import uuid
from typing import Self

from pydantic import BaseModel, Field

from tyrantera.harness.models import BackgroundRun, HarnessRun
from tyrantera.harness.releases import ReleaseStage
from tyrantera.harness.runtime.engine import RunState
from tyrantera.harness.runtime.runner import ResultEvent, RunOut


class CallError(BaseModel):
    code: str
    message: str = Field(description="For you, not for your users.")


class CallOut(BaseModel):
    id: uuid.UUID
    status: RunState = Field(
        description="Only `completed` has an output. A background run is `queued` or `running` "
        "until it ends."
    )
    revision: int
    stage: ReleaseStage
    output: str | None = Field(
        description="The accepted response. With a JSON output contract, it is that JSON as text. "
        "When you look up a run, null unless the harness stores content. The output of a "
        "background run is there for 24 hours in any case."
    )
    failure_message: str = Field(
        description="What the harness says to its user on failure. Empty when completed, and "
        "before it ended."
    )
    error: CallError | None
    cut_off: bool = Field(description="The model reached the output limit.")
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None = Field(description="An estimate from list prices, if known.")
    duration_ms: int | None = Field(description="Null until it has ended.")

    @classmethod
    def build(cls, run: RunOut | HarnessRun, output: str | None, failure_message: str) -> Self:
        failed = run.error_code is not None
        return cls(
            id=run.id,
            status=RunState(run.status),
            revision=run.revision,
            stage=ReleaseStage(run.stage or ""),
            output=output,
            failure_message=failure_message,
            error=CallError(code=run.error_code or "", message=run.error_message or "")
            if failed
            else None,
            cut_off=run.cut_off,
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cost_usd=run.cost_usd,
            duration_ms=run.duration_ms,
        )

    @classmethod
    def ended(cls, event: ResultEvent) -> Self:
        return cls.build(event.run, event.output, event.failure_message)

    @classmethod
    def unfinished(cls, run: BackgroundRun) -> Self:
        return cls(
            id=run.id,
            status=RunState.queued if run.owner is None else RunState.running,
            revision=run.revision,
            stage=ReleaseStage(run.stage),
            output=None,
            failure_message="",
            error=None,
            cut_off=False,
            input_tokens=None,
            output_tokens=None,
            cost_usd=None,
            duration_ms=None,
        )
