"""Checks a response against the output schema."""

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

_MAX_PROBLEMS = 10


def _refuse(constant: str) -> None:
    raise ValueError(f"{constant} is not JSON")


def check(text: str, schema: dict[str, Any]) -> list[str]:
    """What is wrong with `text`, or nothing. Never quotes it, so the result is safe to store."""
    try:
        value = json.loads(text, parse_constant=_refuse)
    except (ValueError, RecursionError):
        return ["The response is not valid JSON."]
    try:
        errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: e.json_path)
    except RecursionError:
        return ["The response is nested too deeply to check."]
    return [_describe(e) for e in errors[:_MAX_PROBLEMS]]


def _describe(error: ValidationError) -> str:
    if error.validator == "required":
        return f"{error.json_path}: {error.message}."
    if error.validator == "additionalProperties":
        return f"{error.json_path}: has a field the schema does not list."
    expected = json.dumps(error.validator_value, ensure_ascii=False)
    return f"{error.json_path}: does not meet {error.validator} {expected[:120]}."
