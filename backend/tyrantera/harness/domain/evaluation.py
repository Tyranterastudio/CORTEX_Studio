"""What a test case expects, whether a run met it, and how two evaluations compare.

Every check here is deterministic: the same run always gets the same verdict.
"""

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from tyrantera.harness.domain.config import Evaluation as Bars
from tyrantera.harness.domain.config import JsonObject

MAX_CASE_CHARACTERS = 100_000

Phrase = Annotated[str, StringConstraints(min_length=1, max_length=10_000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Turn(_Strict):
    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(max_length=100_000)]


class TextCheck(_Strict):
    kind: Literal["contains", "not_contains", "equals"]
    text: Phrase = Field(description="Upper and lower case count as the same, except in `equals`.")


class FieldCheck(_Strict):
    kind: Literal["field_equals"]
    path: Name = Field(description="Keys and list positions joined by dots: `items.0.name`.")
    value: JsonValue


class ToolCheck(_Strict):
    kind: Literal["tool_used", "tool_not_used"]
    tool: Name


class ModelCheck(_Strict):
    kind: Literal["model_used"]
    model: Name


class TimeCheck(_Strict):
    kind: Literal["max_duration"]
    ms: Annotated[int, Field(ge=1, le=3_600_000)]


Check = Annotated[
    TextCheck | FieldCheck | ToolCheck | ModelCheck | TimeCheck, Field(discriminator="kind")
]


class CaseContent(_Strict):
    name: Name
    values: Annotated[JsonObject, Field(max_length=200)] = Field(
        default={}, description="Variables, and `user_message`."
    )
    history: Annotated[list[Turn], Field(max_length=100)] = []
    expect: Literal["answer", "blocked"] = Field(
        default="answer", description="`blocked` passes only when a guardrail stops the run."
    )
    checks: Annotated[list[Check], Field(max_length=20)] = []

    @model_validator(mode="after")
    def _makes_sense(self) -> Self:
        if self.expect == "blocked" and any(
            isinstance(c, TextCheck | FieldCheck) for c in self.checks
        ):
            raise ValueError("a blocked run has no response, so its response cannot be checked")
        if len(self.model_dump_json()) > MAX_CASE_CHARACTERS:
            raise ValueError(f"a test case can hold {MAX_CASE_CHARACTERS:,} characters")
        return self

    def content(self) -> JsonObject:
        """What decides the verdict. Renaming a case leaves it comparable."""
        return self.model_dump(mode="json", exclude={"name"})


class CheckResult(BaseModel):
    kind: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class Observed:
    """The parts of a finished run that a case can be judged on."""

    completed: bool
    output: str | None
    error_code: str | None
    error_message: str | None
    model: str | None
    tools_used: frozenset[str]
    duration_ms: int


def judge(case: CaseContent, seen: Observed) -> list[CheckResult]:
    """One result for the outcome and one for each check. The case passes when all do."""
    if case.expect == "blocked":
        met = seen.error_code == "policy_blocked"
        detail = "A guardrail blocked it."
        if not met:
            detail = "It was answered." if seen.completed else seen.error_message or "It failed."
        outcome = CheckResult(kind="blocked", passed=met, detail=detail)
    else:
        detail = "It was answered." if seen.completed else seen.error_message or "It failed."
        outcome = CheckResult(kind="answered", passed=seen.completed, detail=detail)
    return [outcome, *(_check(c, seen) for c in case.checks)]


def _check(check: Check, seen: Observed) -> CheckResult:
    passed, detail = _verdict(check, seen)
    return CheckResult(kind=check.kind, passed=passed, detail=detail)


def _verdict(check: Check, seen: Observed) -> tuple[bool, str]:
    match check:
        case TextCheck() | FieldCheck() if seen.output is None:
            return False, "There is no response to check."
        case TextCheck(kind="equals"):
            same = (seen.output or "").strip() == check.text.strip()
            return same, f"The response is {'' if same else 'not '}exactly {_quoted(check.text)}."
        case TextCheck():
            found = check.text.casefold() in (seen.output or "").casefold()
            wanted = check.kind == "contains"
            verb = "contains" if found else "does not contain"
            return found == wanted, f"The response {verb} {_quoted(check.text)}."
        case FieldCheck():
            return _field(check, seen.output or "")
        case ToolCheck():
            used = check.tool in seen.tools_used
            detail = f"{check.tool} was {'' if used else 'not '}used."
            return used == (check.kind == "tool_used"), detail
        case ModelCheck():
            return seen.model == check.model, f"{seen.model or 'No model'} answered."
        case TimeCheck():
            detail = f"It took {seen.duration_ms:,} ms, with {check.ms:,} ms allowed."
            return seen.duration_ms <= check.ms, detail


def _field(check: FieldCheck, output: str) -> tuple[bool, str]:
    try:
        value = json.loads(output)
    except (ValueError, RecursionError):
        return False, "The response is not JSON."
    for key in check.path.split("."):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdecimal() and int(key) < len(value):
            value = value[int(key)]
        else:
            return False, f"The response has no {check.path}."
    # Python treats true as 1, which JSON does not.
    same = _canonical(value) == _canonical(check.value)
    return same, f"{check.path} is {_quoted(value)}."


def _canonical(value: JsonValue) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, dict):
        return json.dumps({k: _canonical(v) for k, v in value.items()}, sort_keys=True)
    if isinstance(value, list):
        return json.dumps([_canonical(v) for v in value])
    return json.dumps(value)


def _quoted(value: JsonValue) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 120 else text[:119] + "…"


# Comparing


class ResultStatus(StrEnum):
    pending = "pending"
    passed = "passed"
    failed = "failed"


@dataclass(frozen=True)
class Scored:
    case_key: str
    case_hash: str
    status: ResultStatus
    duration_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None = None


class Summary(BaseModel):
    total: int
    passed: int
    failed: int
    pass_rate: float | None = Field(description="Of the cases that ran. Null when none did.")
    average_duration_ms: int | None
    p95_duration_ms: int | None = Field(
        description="At least 95% of cases took this long or less. Under 20 cases, the slowest."
    )
    average_tokens: int | None = Field(description="Input and output, where the provider counted.")
    average_cost_usd: float | None = Field(
        description="Estimated from list prices. Null unless every case that ran has a cost."
    )


class CaseChange(StrEnum):
    regressed = "regressed"
    improved = "improved"
    same = "same"
    not_comparable = "not_comparable"


class BarResult(BaseModel):
    bar: Literal["min_pass_rate", "max_regressions", "max_p95_latency_ms"]
    limit: float
    actual: float | None
    met: bool | None = Field(description="Null when it could not be measured.")


Recommendation = Literal["ready", "not_ready", "incomplete", "no_bars"]


def summarise(results: Sequence[Scored]) -> Summary:
    ran = [r for r in results if r.status != ResultStatus.pending]
    passed = sum(r.status == ResultStatus.passed for r in ran)
    durations = sorted(r.duration_ms for r in ran if r.duration_ms is not None)
    tokens = [
        r.input_tokens + r.output_tokens
        for r in ran
        if r.input_tokens is not None and r.output_tokens is not None
    ]
    costs = [r.cost_usd for r in ran if r.cost_usd is not None]
    return Summary(
        total=len(results),
        passed=passed,
        failed=len(ran) - passed,
        pass_rate=passed / len(ran) if ran else None,
        average_duration_ms=round(sum(durations) / len(durations)) if durations else None,
        p95_duration_ms=durations[math.ceil(0.95 * len(durations)) - 1] if durations else None,
        average_tokens=round(sum(tokens) / len(tokens)) if tokens else None,
        average_cost_usd=sum(costs) / len(costs) if costs and len(costs) == len(ran) else None,
    )


def changes(candidate: Sequence[Scored], baseline: Sequence[Scored]) -> Mapping[str, CaseChange]:
    """How each candidate case moved. Only a case that asked the same thing both times counts."""
    before = {r.case_key: r for r in baseline}
    return {r.case_key: _change(r, before.get(r.case_key)) for r in candidate}


def _change(now: Scored, then: Scored | None) -> CaseChange:
    if (
        then is None
        or then.case_hash != now.case_hash
        or ResultStatus.pending in (now.status, then.status)
    ):
        return CaseChange.not_comparable
    if now.status == then.status:
        return CaseChange.same
    return CaseChange.improved if now.status == ResultStatus.passed else CaseChange.regressed


def against_bars(bars: Bars, summary: Summary, regressions: int | None) -> list[BarResult]:
    """`regressions` is None when there is nothing to compare with."""
    results: list[BarResult] = []
    if (rate := bars.min_pass_rate) is not None:
        got = summary.pass_rate
        met = None if got is None else got >= rate
        results.append(BarResult(bar="min_pass_rate", limit=rate, actual=got, met=met))
    if (most := bars.max_regressions) is not None:
        met = None if regressions is None else regressions <= most
        results.append(BarResult(bar="max_regressions", limit=most, actual=regressions, met=met))
    if (slowest := bars.max_p95_latency_ms) is not None:
        p95 = summary.p95_duration_ms
        met = None if p95 is None else p95 <= slowest
        results.append(BarResult(bar="max_p95_latency_ms", limit=slowest, actual=p95, met=met))
    return results


def recommend(results: Sequence[BarResult], *, finished: bool) -> Recommendation:
    if not results:
        return "no_bars"
    if not finished:
        return "incomplete"
    if any(r.met is False for r in results):
        return "not_ready"
    return "incomplete" if any(r.met is None for r in results) else "ready"
