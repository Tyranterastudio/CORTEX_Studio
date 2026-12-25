"""Evaluates conditions, for conditional instructions now and for routing in the runtime."""

from collections.abc import Mapping

from pydantic import JsonValue

from tyrantera.harness.domain.config import Condition, Variable


def effective_value(
    name: str, declared: Mapping[str, Variable], values: Mapping[str, JsonValue]
) -> JsonValue:
    """The given value, else the default of an optional variable, else None."""
    if name in values:
        return values[name]
    variable = declared.get(name)
    return None if variable is None or variable.required else variable.default


def _number(value: JsonValue) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    return None


def _same(left: JsonValue, right: JsonValue) -> bool:
    # Python treats True and 1 as equal. JSON does not.
    return isinstance(left, bool) == isinstance(right, bool) and left == right


def matches(condition: Condition, value: JsonValue) -> bool:
    """Whether `value` meets the condition. No value never does, not even for `not_equals`."""
    if value is None:
        return False
    expected = condition.value
    match condition.operator:
        case "equals":
            return _same(value, expected)
        case "not_equals":
            return not _same(value, expected)
        case "in":
            return isinstance(expected, list) and any(_same(value, e) for e in expected)
        case _:
            left, right = _number(value), _number(expected)
            if left is None or right is None:
                return False
            return left > right if condition.operator == "greater_than" else left < right
