"""Checks a response against the output schema."""

import json
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

_MAX_PROBLEMS = 10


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
    try:
        errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: e.json_path)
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
