"""Checks a response against the output schema."""

import json
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError

_MAX_PROBLEMS = 10
_MAX_SECONDS = 2.0
_ends: ContextVar[float] = ContextVar("ends")

Follow = Callable[[Any, Any, Any, Any], Iterator[ValidationError] | None]


def _timed(follow: Follow) -> Follow:
    def timed(validator: Any, ref: Any, instance: Any, schema: Any) -> Any:
        if time.monotonic() > _ends.get():
            raise TimeoutError
        return follow(validator, ref, instance, schema)

    return timed


# A small schema can be a lot of work only by referring to itself, so that is where time is checked.
_Validator = validators.extend(  # type: ignore[no-untyped-call]
    Draft202012Validator,
    {k: _timed(Draft202012Validator.VALIDATORS[k]) for k in ("$ref", "$dynamicRef")},
)


def _refuse(constant: str) -> None:
    raise ValueError(f"{constant} is not JSON")


@dataclass(frozen=True)
class Parsed:
    value: Any


def parse(text: str) -> Parsed | None:
    """The JSON in `text`, or None when it is not JSON."""
    try:
        return Parsed(json.loads(text, parse_constant=_refuse))
    except (ValueError, RecursionError):
        return None


def check(text: str, schema: dict[str, Any]) -> list[str]:
    """What is wrong with `text`, or nothing. Never quotes it, so the result is safe to store."""
    parsed = parse(text)
    if parsed is None:
        return ["The response is not valid JSON."]
    return check_value(parsed.value, schema)


def check_value(value: object, schema: dict[str, Any]) -> list[str]:
    _ends.set(time.monotonic() + _MAX_SECONDS)
    try:
        errors = sorted(_Validator(schema).iter_errors(value), key=lambda e: e.json_path)
    except TimeoutError:
        return ["The schema takes too long to check. Refer to fewer definitions from one another."]
    except RecursionError:
        return ["This is nested too deeply to check."]
    return [_describe(e) for e in errors[:_MAX_PROBLEMS]]


def _describe(error: ValidationError) -> str:
    if error.validator == "required":
        return f"{error.json_path}: {error.message}."
    if error.validator == "additionalProperties":
        return f"{error.json_path}: has a field the schema does not list."
    expected = json.dumps(error.validator_value, ensure_ascii=False)
    return f"{error.json_path}: does not meet {error.validator} {expected[:120]}."
